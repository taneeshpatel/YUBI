"""Run paired historical execution and net-value checks on the frozen local real bundle."""
import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import fmean, median

import numpy as np

from aegis.domain import digest
from aegis.ingest import atomic
from aegis.ledger import Ledger
from aegis.mandates import compile_mandate, profiles
from aegis.real_data import EQUITY_SPECS, ETF_SPECS, real_market
from aegis.replay import run


def raw_bars(root):
    names = {ticker: sym for sym, ticker, *_ in EQUITY_SPECS + ETF_SPECS}
    selected = {}
    for path in sorted((root/"normalized").glob("*.json")):
        if "query1.finance.yahoo.com" not in json.loads(path.read_bytes()).get("origin",""):
            continue
        charts = json.loads(path.with_suffix(".raw").read_bytes()).get("chart",{}).get("result")
        if not charts:
            continue
        chart = charts[0]
        symbol = names.get(chart["meta"]["symbol"])
        if symbol and len(chart.get("timestamp",[])) > len(selected.get(symbol,{}).get("timestamp",[])):
            selected[symbol] = chart
    bars = {}
    for symbol,chart in selected.items():
        quotes = chart["indicators"]["quote"][0]
        for i,ts in enumerate(chart["timestamp"]):
            values = [quotes[k][i] for k in ("open","low","high","close","volume")]
            if all(v is not None and v>0 for v in values):
                bars[symbol,datetime.fromtimestamp(ts,timezone.utc).date().isoformat()] = values
    return bars


def evaluate(strategy,market,accounts,releases,news,meta,bars,out):
    ledger = Ledger()
    try:
        report = run(ledger,market,accounts,start=date(2025,1,1),end=date(2026,12,4),
                     strategy=strategy,source=meta["source"],benchmark_symbol=meta["benchmark"],
                     releases=releases,news=news,sample_flows=False)
        if report["audit"]["findings"]:
            raise ValueError(report["audit"])
        gross = defaultdict(int)
        rows = []
        counts = Counter()
        turnover = Counter()
        adverse_open = 0.
        covered_value = 0
        for account,day,raw,proposal in ledger.db.execute(
            "SELECT e.account,e.day,e.evidence,a.proposal FROM events e JOIN approvals a "
            "ON e.id=a.id AND e.account=a.account WHERE e.kind='fill' ORDER BY e.day,e.account"):
            e,p = json.loads(raw),json.loads(proposal)
            k,q,px = e["symbol"],e["quantity"],e["price"]
            value = abs(q)*px
            turnover[account]+=value
            if day<=p["decided"]:
                raise ValueError("fill at or before decision")
            bar = bars.get((k,day))
            row = dict(account=account,decided=p["decided"],filled=day,symbol=k,units=q,price_paise=px,
                       fee_paise=e["fee"],bar_low="",bar_high="",bar_volume="",in_range="",open_gap_bps="")
            if bar:
                op,lo,hi,cl,vol = bar
                inside = round(lo*100)<=px<=round(hi*100)
                gap = (op*100/px-1)*(1 if q>0 else -1)
                row.update(bar_low=lo,bar_high=hi,bar_volume=vol,in_range=inside,open_gap_bps=round(gap*10000,2))
                counts["bar_checked"]+=1
                counts["inside_range"]+=int(inside)
                gross[k,day]+=abs(q)
                adverse_open+=gap*value
                covered_value+=value
            else:
                counts["unverified_"+market.instruments[k].kind.value]+=1
            rows.append(row)
        with (out/(strategy+"_fills.csv")).open("w",newline="",encoding="utf8") as f:
            writer=csv.DictWriter(f,fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        ratios=[q/bars[key][-1] for key,q in gross.items()]
        accounts_by_id={m.account:m for m in accounts}
        returns={k:v["net_twr"] for k,v in report["metrics"].items()}
        extra_cost={k:turnover[k]/m.capital for k,m in accounts_by_id.items()}
        daily=defaultdict(list)
        for account,nav in ledger.db.execute("SELECT account,value FROM snapshots ORDER BY account,day"):
            daily[account].append(nav/accounts_by_id[account].capital)
        nav=np.mean(list(daily.values()),axis=0)
        path=np.r_[1.,nav]
        daily_return=np.diff(path)/path[:-1]
        summary=dict(net_return=fmean(returns.values()),max_drawdown=float(max(1-path/np.maximum.accumulate(path))),
                     net_return_extra_20bps=fmean(returns[k]-.002*extra_cost[k] for k in returns),
                     fees_rupees=report["fees_paise"]/100,fills=len(rows),checks=dict(counts),
                     covered_notional_fraction=covered_value/sum(turnover.values()),asset_days=len(ratios),
                     asset_days_over_1pct_volume=sum(r>.01 for r in ratios),max_volume_fraction=max(ratios,default=None),
                     weighted_adverse_open_gap_bps=adverse_open/covered_value*10000 if covered_value else None,
                     approval_status=report["approval_status"],audit=report["audit"],run_hash=report["run_sha256"])
        return summary,returns,daily_return,report["dataset_sha256"],report["sessions"]
    finally:
        ledger.close()


def main():
    out=Path("runs/execution_and_value")
    out.mkdir(parents=True,exist_ok=True)
    market,releases,news,meta=real_market()
    accounts=[compile_mandate(m.account,m.capital,m.target,m.tolerance,m.horizon,date(2025,1,1),
                              liquidity=m.cash_floor,capacity=m.loss_capacity,confirmed=True,allowed=m.allowed)
              for m in profiles(50)]
    bars=raw_bars(Path("data/private"))
    results={}
    for strategy in ("full","periodic"):
        results[strategy]=evaluate(strategy,market,accounts,releases,news,meta,bars,out)
        print(strategy,results[strategy][0],flush=True)
    a,b=results["full"],results["periodic"]
    assert a[3:]==b[3:]
    rng=np.random.default_rng(1707)
    horizon=len(a[2])
    diffs=[]
    for _ in range(2000):
        starts=rng.integers(horizon,size=(horizon+20)//21)
        indices=((starts[:,None]+np.arange(21))%horizon).ravel()[:horizon]
        diffs.append(np.prod(1+a[2][indices])-np.prod(1+b[2][indices]))
    edges=[a[1][k]-b[1][k] for k in a[1]]
    result=dict(start="2025-01-01",end="2026-12-04",sessions=a[4],accounts=len(accounts),
                dataset_sha256=a[3],strategies={k:v[0] for k,v in results.items()},
                paired_edge=fmean(edges),paired_median=median(edges),ahead=sum(x>1e-9 for x in edges),
                tied=sum(abs(x)<=1e-9 for x in edges),paired_block_bootstrap_95=np.quantile(diffs,[.025,.975]).tolist())
    atomic(out/"summary.json",json.dumps(result,indent=2,allow_nan=False).encode())
    print("Saved",out/"summary.json",flush=True)


if __name__=="__main__":
    main()
