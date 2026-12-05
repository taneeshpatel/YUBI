"""Deterministic synthetic research replay and normalized-data entry point."""
import argparse
import json
import platform
import time
from collections import defaultdict
from datetime import date
from pathlib import Path
from statistics import fmean,stdev
from math import sqrt

from .audit import verify
from .domain import canonical,digest
from .ingest import atomic
from .intelligence import macro,forecasts,validate_forecasts
from .ledger import Ledger
from .mandates import profiles
from .market import sample_market
from .workflow import step


def run(ledger,market,accounts,*,start=date(2024,1,1),end=date(2025,12,31),strategy="full",
        source="synthetic-weekday-fixture", benchmark_symbol="INDEX", progress=None, sample_flows=True,
        releases=(), news=()):
    if strategy not in ("full","buy-hold","periodic","momentum","mv","hrp"):
        raise ValueError("unknown strategy")
    snapshots = list(market.stream())
    valid = [s for s in snapshots if start<=s.day<=end]
    if not valid or benchmark_symbol not in valid[0].ticks:
        raise ValueError("no replay dates or missing benchmark")
    accounts = list(accounts)
    data_hash = digest([s.id for s in snapshots])
    config = digest([data_hash,accounts,start,end,strategy,source,benchmark_symbol,sample_flows])
    ledger.db.execute("CREATE TABLE IF NOT EXISTS run_config(id INTEGER PRIMARY KEY CHECK(id=1),hash TEXT)")
    old = ledger.db.execute("SELECT hash FROM run_config").fetchone()
    if old and old[0]!=config:
        raise ValueError("database belongs to a different run")
    ledger.db.execute("INSERT OR IGNORE INTO run_config VALUES(1,?)",(config,))
    for m in accounts:
        if not ledger.db.execute("SELECT 1 FROM accounts WHERE id=?",(m.account,)).fetchone():
            ledger.open(m)
    prev_index = valid[0].history[benchmark_symbol][-1]
    benchmark = {m.account:1. for m in accounts}
    relative, daily = defaultdict(list),defaultdict(list)
    month_growth = defaultdict(lambda:1.)
    month_bench = defaultdict(lambda:1.)
    prev_value = {m.account:m.capital for m in accounts}
    costs = defaultdict(int)
    previous = None
    times = []
    for s in valid:
        if s.ticks[benchmark_symbol].observed!=s.day:
            raise ValueError("missing benchmark on replay date "+str(s.day))
        ctx = macro(s, releases, news)
        fc = forecasts(s,market.instruments,ctx)
        idx = s.history[benchmark_symbol][-1]
        market_return = idx/prev_index-1
        review = previous is None or s.day.month!=previous.month
        with ledger.transaction():
            for i,m in enumerate(accounts):
                now = time.perf_counter()
                bret = m.equity_cap*market_return
                benchmark[m.account] *= 1+bret
                if review and previous:
                    relative[m.account].append(month_growth[m.account]/month_bench[m.account]-1)
                    month_growth[m.account]=month_bench[m.account]=1.
                flow = 0
                if sample_flows and s.day == date(2024,7,15) and i%7==1:
                    flow = m.capital//20
                if sample_flows and s.day == date(2025,2,3) and i%9==2:
                    flow = -m.capital//100
                step(ledger,m,s,market.instruments,ctx,fc,benchmark[m.account],review,
                     relative[m.account],flow,strategy)
                value = ledger.db.execute("SELECT value FROM snapshots WHERE account=? AND day=?",
                                          (m.account,s.day.isoformat())).fetchone()[0]
                ret = (value-flow)/prev_value[m.account]-1
                daily[m.account].append(ret)
                month_growth[m.account] *= 1+ret
                month_bench[m.account] *= 1+bret
                prev_value[m.account] = value
                times.append((time.perf_counter()-now)*1000)
        previous,prev_index = s.day,idx
        if progress:
            progress(s.day)
    account_metrics = {}
    for m in accounts:
        series = daily[m.account]
        growth,peak,dd = 1.,1.,0.
        for r in series:
            growth *= 1+r
            peak = max(peak,growth)
            dd = max(dd,1-growth/peak)
        sigma = stdev(series) if len(series)>1 else 0
        tail = sorted(series)[:max(1,round(.05*len(series)))]
        downside = sqrt(fmean(min(0,r)**2 for r in series))
        account_metrics[m.account] = {"end_paise":prev_value[m.account],"net_twr":growth-1,
            "annualized":growth**(252/len(series))-1,"volatility":sigma*sqrt(252),"drawdown":dd,
            "sharpe_rf_zero":fmean(series)*sqrt(252)/sigma if sigma else None,
            "sortino_rf_zero":fmean(series)*sqrt(252)/downside if downside else None,
            "cvar95":-fmean(tail),"benchmark_excess":growth-benchmark[m.account],"feasible":m.feasible}
    audit = verify(ledger,market.instruments)
    events = [tuple(r) for r in ledger.db.execute("SELECT account,id,day,kind,evidence FROM events ORDER BY account,rowid")]
    snapshots_hash = digest([tuple(r) for r in ledger.db.execute("SELECT * FROM snapshots ORDER BY account,day")])
    status = dict(ledger.db.execute("SELECT status,count(*) FROM approvals GROUP BY status").fetchall())
    times.sort()
    latency = {f"p{p}":times[min(len(times)-1,int(len(times)*p/100))] for p in (50,95,99)}
    fees = ledger.db.execute("SELECT COALESCE(SUM(amount),0) FROM journal WHERE book='fees'").fetchone()[0]
    return {"source":source,"start":str(valid[0].day),"end":str(valid[-1].day),"sessions":len(valid),
            "accounts":len(accounts),"strategy":strategy,"dataset_sha256":data_hash,"run_sha256":digest([config,events,snapshots_hash,status]),
            "metrics":account_metrics,"fees_paise":fees,"approval_status":status,"audit":audit,"forecast_validation":validate_forecasts(snapshots,market.instruments),
            "account_step_ms":latency,"python":platform.python_version()}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--accounts",type=int,default=50)
    p.add_argument("--seed",type=int,default=17)
    p.add_argument("--output",type=Path,default=Path("runs/demo"))
    p.add_argument("--strategy",choices=["full","buy-hold","periodic","momentum","mv","hrp"],default="full")
    p.add_argument("--bundle",type=Path,help="Normalized historical bundle directory")
    p.add_argument("--market",choices=["auto","real","synthetic"],default="auto")
    p.add_argument("--start",default="2024-01-01")
    p.add_argument("--end",default="2025-12-31")
    args = p.parse_args()
    if not 1<=args.accounts<=500:
        p.error("choose 1 to 500 accounts")
    args.output.mkdir(parents=True,exist_ok=True)
    begin = time.perf_counter()
    if args.bundle:
        from .historical import load_bundle
        market, settings = load_bundle(args.bundle)
    elif args.market=="real" or (args.market=="auto" and __import__("aegis.real_data",fromlist=["has_real_sources"]).has_real_sources()):
        from .real_data import real_market
        market, releases, news_events, meta = real_market()
        settings = {"source": meta["source"], "benchmark_symbol": meta["benchmark"], "releases": releases, "news": news_events}
    else:
        market,settings = sample_market(args.seed),{}
    l = Ledger(args.output/"ledger.sqlite")
    try:
        report = run(l,market,profiles(args.accounts),start=date.fromisoformat(args.start),
                     end=date.fromisoformat(args.end),strategy=args.strategy,**settings)
    finally:
        l.close()
    report["elapsed_seconds"] = round(time.perf_counter()-begin,3)
    atomic(args.output/"report.json", json.dumps(report,indent=2,allow_nan=False).encode())
    print(json.dumps({k:report[k] for k in ("source","accounts","sessions","run_sha256","elapsed_seconds","audit")},indent=2))
    if report["audit"]["findings"]:
        raise SystemExit(1)


if __name__=="__main__":
    main()
