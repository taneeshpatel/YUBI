"""Run the four offline strategies on identical markets, mandates and cash flows."""
from datetime import date
import argparse
import json
from pathlib import Path
from statistics import fmean

from .ingest import atomic
from .ledger import Ledger
from .mandates import profiles
from .market import sample_market
from .replay import run


def compare(accounts=50, seed=17, market_mode="auto", start=date(2024, 1, 1), end=date(2025, 12, 31)):
    from .real_data import has_real_sources, real_market
    if market_mode == "real" or (market_mode == "auto" and has_real_sources()):
        market, releases, news_events, meta = real_market()
        kwargs = {"source": meta["source"], "benchmark_symbol": meta["benchmark"], "releases": releases, "news": news_events}
    else:
        market = sample_market(seed)
        kwargs = {}
    mandates = list(profiles(accounts))
    strategies = []
    for name in ("full", "periodic", "momentum", "buy-hold"):
        ledger = Ledger()
        try:
            report = run(ledger, market, mandates, start=start, end=end, strategy=name, **kwargs)
        finally:
            ledger.close()
        if report["audit"]["findings"]:
            raise ValueError(f"{name} failed reconciliation: {report['audit']['findings']}")
        metrics = list(report["metrics"].values())
        strategies.append({
            "strategy": name,
            "mean_net_twr": fmean(m["net_twr"] for m in metrics),
            "mean_max_drawdown": fmean(m["drawdown"] for m in metrics),
            "fees_paise": report["fees_paise"],
            "audit": report["audit"],
            "run_sha256": report["run_sha256"],
        })
    return {"source": report["source"], "seed": seed, "accounts": accounts,
            "sessions": report["sessions"], "start": report["start"], "end": report["end"],
            "dataset_sha256": report["dataset_sha256"], "strategies": strategies}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accounts", type=int, default=50)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--output", type=Path, default=Path("runs/comparison.json"))
    parser.add_argument("--market", choices=["auto", "real", "synthetic"], default="auto")
    parser.add_argument("--start", default="2024-01-01")
    parser.add_argument("--end", default="2025-12-31")
    args = parser.parse_args()
    if not 1 <= args.accounts <= 500:
        parser.error("choose 1 to 500 accounts")
    result = compare(args.accounts, args.seed, args.market, date.fromisoformat(args.start), date.fromisoformat(args.end))
    atomic(args.output, json.dumps(result, indent=2, allow_nan=False).encode())
    for row in result["strategies"]:
        print(f"{row['strategy']:10} {row['mean_net_twr']:8.2%} {row['audit']['fills_checked']:5} fills")


if __name__ == "__main__":
    main()
