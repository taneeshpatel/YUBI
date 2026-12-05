"""Fetch dated Yahoo fundamentals-timeseries & dividend charts for NSE equities via content-addressed ingest."""
from __future__ import annotations

import json
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from aegis.ingest import ingest
from aegis.real_data import EQUITY_SPECS, ETF_SPECS

FUND_TYPES = ",".join([
    "annualTotalRevenue",
    "annualOperatingIncome",
    "annualNetIncome",
    "annualStockholdersEquity",
    "annualTotalDebt",
    "annualOrdinarySharesNumber",
    "annualFreeCashFlow",
    "quarterlyTotalRevenue",
    "quarterlyOperatingIncome",
    "quarterlyNetIncome",
    "quarterlyStockholdersEquity",
    "quarterlyTotalDebt",
    "quarterlyOrdinarySharesNumber",
])

HEADERS = {"User-Agent": "Mozilla/5.0"}


def _all_yahoo_symbols(root: Path) -> list[str]:
    syms = {ys for _, ys, *_ in EQUITY_SPECS}
    for mf in (root / "normalized").glob("*.json"):
        try:
            meta = json.loads(mf.read_text(encoding="utf-8"))
            if "query1.finance.yahoo.com" not in meta.get("origin", ""):
                continue
            raw = json.loads(mf.with_suffix(".raw").read_text(encoding="utf-8"))
            res = (raw.get("chart") or {}).get("result") or []
            if res:
                s = res[0]["meta"]["symbol"]
                if s.endswith(".NS"):
                    syms.add(s)
        except Exception:
            continue
    return sorted(syms)


def _fetch_one(root: Path, sym: str) -> tuple[str, bool, bool]:
    etf_set = {ys for _, ys, *_ in ETF_SPECS}
    ok_div = False
    ok_fund = False
    # Refresh chart with dividends & splits
    try:
        u1 = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?period1=1420070400&period2=1805000000&interval=1d&events=div,split"
        raw1 = urllib.request.urlopen(urllib.request.Request(u1, headers=HEADERS), timeout=12).read()
        ingest(root, "actions", raw1, u1, "Yahoo Finance historical dividends/splits & OHLCV")
        ok_div = True
    except Exception:
        pass
    # Fetch historical annual & quarterly fundamentals for equities
    if sym not in etf_set:
        try:
            u2 = f"https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{sym}?type={FUND_TYPES}&period1=1420070400&period2=1805000000"
            raw2 = urllib.request.urlopen(urllib.request.Request(u2, headers=HEADERS), timeout=12).read()
            ingest(root, "normalized", raw2, u2, "Yahoo Finance dated quarterly & annual fundamentals")
            ok_fund = True
        except Exception:
            pass
    return sym, ok_div, ok_fund


def main() -> None:
    root = Path("data/private")
    syms = _all_yahoo_symbols(root)
    # Prioritize EQUITY_SPECS + top 120 NSE equities to keep ingestion snappy (~15-25s)
    core = [ys for _, ys, *_ in EQUITY_SPECS]
    extra = [s for s in syms if s not in set(core)][:120]
    targets = core + extra
    div_ok, fund_ok = 0, 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(_fetch_one, root, s) for s in targets]
        for f in as_completed(futs):
            _, d_ok, f_ok = f.result()
            div_ok += int(d_ok)
            fund_ok += int(f_ok)
    print(f"FETCHED_FUNDAMENTALS: targets={len(targets)} div_charts={div_ok} fund_series={fund_ok}")


if __name__ == "__main__":
    main()
