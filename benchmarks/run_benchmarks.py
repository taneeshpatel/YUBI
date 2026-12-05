"""Comprehensive Phase 13-14 benchmarks: baselines, ablations, stress tests, and 50-to-500 account scaling."""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import json
import os
import platform
import statistics
import time
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from aegis import intelligence, recovery, replay, workflow
from aegis.audit import verify
from aegis.domain import Instrument, Kind
from aegis.gateway import Gateway
from aegis.ledger import Ledger
from aegis.mandates import compile_mandate, profiles
from aegis.market import Market, MarketSnapshot, Tick, sample_market
from aegis.real_data import has_real_sources, real_market

RFR = 0.065  # Declared Indian 10Y / T-bill risk-free benchmark rate for excess Sharpe calculation


def _summarize(rep: dict, mandates_by_id: dict) -> dict:
    feas = {k: v for k, v in rep["metrics"].items() if v["feasible"]}
    active = {k: v for k, v in feas.items() if v["volatility"] > 0}
    cagrs = [v["annualized"] for v in feas.values()]
    twrs = [v["net_twr"] for v in feas.values()]
    vols = [v["volatility"] for v in active.values()]
    dds = [v["drawdown"] for v in feas.values()]
    cvars = [v["cvar95"] for v in feas.values()]
    excs = [v["benchmark_excess"] for v in feas.values() if v["benchmark_excess"] is not None]
    sharpes_65 = [(v["annualized"] - RFR) / v["volatility"] for v in active.values() if v["volatility"] > 1e-6]
    sortinos = [v["sortino_rf_zero"] for v in active.values() if v["sortino_rf_zero"] is not None]
    goal_hits = sum(1 for k, v in feas.items() if v["annualized"] >= mandates_by_id[k].target)
    return {
        "accounts_total": len(rep["metrics"]),
        "feasible_accounts": len(feas),
        "active_accounts": len(active),
        "mean_cagr": round(statistics.fmean(cagrs), 5) if cagrs else 0.0,
        "median_cagr": round(statistics.median(cagrs), 5) if cagrs else 0.0,
        "mean_net_twr": round(statistics.fmean(twrs), 5) if twrs else 0.0,
        "mean_volatility": round(statistics.fmean(vols), 5) if vols else 0.0,
        "mean_sharpe_rf_6_5pct": round(statistics.fmean(sharpes_65), 4) if sharpes_65 else None,
        "mean_sortino": round(statistics.fmean(sortinos), 4) if sortinos else None,
        "mean_max_drawdown": round(statistics.fmean(dds), 5) if dds else 0.0,
        "mean_cvar95": round(statistics.fmean(cvars), 5) if cvars else 0.0,
        "mean_benchmark_excess": round(statistics.fmean(excs), 5) if excs else 0.0,
        "goal_attainment_rate": round(goal_hits / len(feas), 4) if feas else 0.0,
        "fills": rep["audit"]["fills_checked"],
        "fees_paise": rep["fees_paise"],
        "passive_episodes": rep["audit"]["passive_episodes"],
        "open_passive_episodes": rep["audit"]["open_passive_episodes"],
        "longest_passive_days": rep["audit"]["longest_passive_days"],
        "audit_findings": len(rep["audit"]["findings"]),
        "account_step_ms": {k: round(v, 3) for k, v in rep["account_step_ms"].items()},
        "elapsed_seconds": round(rep.get("elapsed_seconds", 0.0), 3),
        "dataset_sha256": rep["dataset_sha256"],
        "run_sha256": rep["run_sha256"],
    }


def _run_case(market, releases, news, accounts, *, start: date, end: date, strategy: str, meta_source: str, bench: str) -> dict:
    mandates_by_id = {m.account: m for m in accounts}
    t0 = time.perf_counter()
    l = Ledger()
    try:
        rep = replay.run(
            l,
            market,
            accounts,
            start=start,
            end=end,
            strategy=strategy,
            source=meta_source,
            benchmark_symbol=bench,
            releases=releases,
            news=news,
        )
        rep["elapsed_seconds"] = time.perf_counter() - t0
    finally:
        l.close()
    out = _summarize(rep, mandates_by_id)
    out["forecast_validation"] = rep.get("forecast_validation")
    return out


def _stress_scenarios() -> dict:
    """Synthetic forward stress scenarios kept completely separate from historical market performance."""
    base_market = sample_market(end=date(2025, 4, 30))
    snaps = list(base_market.stream())
    base_accounts = [m for m in profiles(10) if m.feasible][:8]
    stress_results = {}

    for name in ("equity_crash_20pct", "rate_shock_200bp", "credit_downgrade", "liquidity_drought"):
        mod_ticks = [t for s in snaps for t in s.ticks.values()]
        mod_insts = dict(base_market.instruments)
        shock_day = snaps[-15].day
        if name == "credit_downgrade":
            bond_sym = next(k for k, v in mod_insts.items() if v.kind == Kind.BOND)
            b = mod_insts[bond_sym]
            mod_insts[bond_sym] = Instrument(b.symbol, b.kind, b.issuer, b.sector, rating=0, maturity=b.maturity, duration=b.duration)
        new_ticks = []
        for t in mod_ticks:
            if t.observed >= shock_day:
                px = t.price
                ex = t.executable
                if name == "equity_crash_20pct" and mod_insts[t.symbol].kind in (Kind.EQUITY, Kind.ETF):
                    px = max(100, int(px * 0.80))
                elif name == "rate_shock_200bp" and mod_insts[t.symbol].kind in (Kind.GSEC, Kind.BOND):
                    dur = max(1.0, mod_insts[t.symbol].duration)
                    px = max(100, int(px * max(0.7, 1.0 - 0.02 * dur)))
                elif name == "liquidity_drought" and mod_insts[t.symbol].kind in (Kind.BOND, Kind.EQUITY):
                    ex = (t.observed.toordinal() % 3 == 0)
                new_ticks.append(Tick(t.symbol, t.observed, t.published, t.available, px, t.revision, ex, t.total_return_index))
            else:
                new_ticks.append(t)
        sm = Market(mod_insts.values(), new_ticks)
        mandates = {m.account: m for m in base_accounts}
        l = Ledger()
        try:
            rep = replay.run(
                l, sm, base_accounts, start=snaps[-45].day, end=snaps[-1].day,
                strategy="full", source=f"synthetic-stress:{name}", benchmark_symbol="INDEX",
            )
        finally:
            l.close()
        stress_results[name] = _summarize(rep, mandates)
    return stress_results


def _rss_mb() -> float:
    """Read current OS process RSS memory in MiB without tracemalloc overhead."""
    if os.name == "nt":
        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.wintypes.DWORD),
                ("PageFaultCount", ctypes.wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]
        k32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        k32.GetCurrentProcess.restype = ctypes.wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [
            ctypes.wintypes.HANDLE,
            ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
            ctypes.wintypes.DWORD,
        ]
        psapi.GetProcessMemoryInfo.restype = ctypes.wintypes.BOOL
        pmc = PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(pmc)
        if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return round(pmc.PeakWorkingSetSize / 1048576, 2)
    return 0.0


def _scaling_profile(market, releases, news, meta) -> list[dict]:
    """Measure cold latency, p50/p95/p99 latency, throughput, and OS peak RSS across 50 to 500 accounts."""
    rows = []
    start_d, end_d = date(2025, 1, 1), date(2025, 1, 31)
    for n_acc in (50, 150, 300, 500):
        accs = list(profiles(n_acc))
        t0 = time.perf_counter()
        l = Ledger()
        try:
            rep = replay.run(
                l, market, accs, start=start_d, end=end_d, strategy="full",
                source=meta["source"], benchmark_symbol=meta["benchmark"],
                releases=releases, news=news,
            )
        finally:
            l.close()
        dt = time.perf_counter() - t0
        acct_sessions = n_acc * rep["sessions"]
        rows.append({
            "accounts": n_acc,
            "sessions": rep["sessions"],
            "account_sessions": acct_sessions,
            "elapsed_seconds": round(dt, 3),
            "throughput_acct_sessions_per_sec": round(acct_sessions / max(dt, 1e-6), 1),
            "peak_rss_mb": _rss_mb(),
            "account_step_ms": {k: round(v, 3) for k, v in rep["account_step_ms"].items()},
            "audit_findings": len(rep["audit"]["findings"]),
        })
    return rows


def main() -> dict:
    t_cold0 = time.perf_counter()
    if has_real_sources():
        market, releases, news, meta = real_market()
    else:
        market = sample_market(end=date(2025, 12, 31))
        releases, news = (), ()
        meta = {"source": "Synthetic sample market", "benchmark": "INDEX"}
    cold_load_s = round(time.perf_counter() - t_cold0, 3)

    accs_50 = list(profiles(50))
    strategies = ("full", "mv", "hrp", "momentum", "periodic", "buy-hold")

    # 1. Two-year replay (2024-2025) & 2025 held-out replay across strategies
    baselines_2y = {
        s: _run_case(market, releases, news, accs_50, start=date(2024, 1, 1), end=date(2025, 12, 31),
                     strategy=s, meta_source=meta["source"], bench=meta["benchmark"])
        for s in strategies
    }
    baselines_2025 = {
        s: _run_case(market, releases, news, accs_50, start=date(2025, 1, 1), end=date(2025, 12, 31),
                     strategy=s, meta_source=meta["source"], bench=meta["benchmark"])
        for s in ("full", "periodic", "momentum", "buy-hold")
    }

    # Reproducibility check on full 2024-2025 replay
    repeat_full = _run_case(market, releases, news, accs_50, start=date(2024, 1, 1), end=date(2025, 12, 31),
                            strategy="full", meta_source=meta["source"], bench=meta["benchmark"])
    reproducible = repeat_full["run_sha256"] == baselines_2y["full"]["run_sha256"]

    # 2. Ablations on 2024-2025 identical data & accounts
    ablations = {}
    with patch("aegis.replay.macro", side_effect=lambda s, *a, **kw: intelligence.Macro(s.day, "neutral", 1.0, (), True)):
        ablations["no_macro"] = _run_case(
            market, (), (), accs_50, start=date(2024, 1, 1), end=date(2025, 12, 31),
            strategy="full", meta_source=meta["source"], bench=meta["benchmark"],
        )
    with patch.object(intelligence, "_trained_model", return_value=None):
        intelligence._FORECAST_CACHE.clear()
        ablations["no_ml"] = _run_case(
            market, releases, news, accs_50, start=date(2024, 1, 1), end=date(2025, 12, 31),
            strategy="full", meta_source=meta["source"], bench=meta["benchmark"],
        )
    intelligence._FORECAST_CACHE.clear()
    hold_only = [recovery.Decision("hold", 0.0, (), "ablation-no-recovery")]
    with patch.object(workflow, "options", return_value=hold_only):
        ablations["no_recovery"] = _run_case(
            market, releases, news, accs_50, start=date(2024, 1, 1), end=date(2025, 12, 31),
            strategy="full", meta_source=meta["source"], bench=meta["benchmark"],
        )

    # 3. Separate Synthetic Stress Scenarios
    stress = _stress_scenarios()

    # 4. 50-to-500 Account Scaling Profile
    scaling = _scaling_profile(market, releases, news, meta)

    report = {
        "environment": {
            "python": platform.python_version(),
            "os": f"{platform.system()} {platform.release()}",
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
            "market_source": meta["source"],
            "cold_market_load_seconds": cold_load_s,
            "risk_free_rate_assumption": RFR,
            "deterministic_repeat_sha256_match": reproducible,
        },
        "two_year_2024_2025_baselines_50_accounts": baselines_2y,
        "year_2025_baselines_50_accounts": baselines_2025,
        "ablations_2024_2025_50_accounts": ablations,
        "synthetic_stress_scenarios_separate": stress,
        "scaling_50_to_500_accounts_q1_2025": scaling,
    }
    out_dir = Path("benchmarks")
    out_dir.mkdir(exist_ok=True)
    (out_dir / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    # Compact summary table
    b_rows = "\n".join(
        f"| `{s}` | {d['mean_cagr']:.2%} | {d['mean_volatility']:.2%} | {d['mean_sharpe_rf_6_5pct']} | {d['mean_max_drawdown']:.2%} | {d['mean_benchmark_excess']:+.2%} | {d['goal_attainment_rate']:.1%} | {d['fills']} | {d['audit_findings']} |"
        for s, d in baselines_2y.items()
    )
    sc_rows = "\n".join(
        f"| {r['accounts']} | {r['account_sessions']} | {r['elapsed_seconds']}s | {r['throughput_acct_sessions_per_sec']} | {r['peak_rss_mb']} MB | {r['account_step_ms']['p50']} / {r['account_step_ms']['p95']} / {r['account_step_ms']['p99']} ms | {r['audit_findings']} |"
        for r in scaling
    )
    (out_dir / "REPORT.md").write_text(
        f"# AEGIS Measured Benchmarks & Scaling Report\n\n"
        f"- **Market Source:** {meta['source']}\n"
        f"- **Declared Environment:** Python {platform.python_version()}, {platform.system()} {platform.release()}, {os.cpu_count()} vCPUs\n"
        f"- **Repeat Run `run_sha256` Match:** `{reproducible}` (`{baselines_2y['full']['run_sha256']}`)\n\n"
        f"## 1. Two-Year Held-Out Baseline Comparison (2024–2025, 50 Accounts)\n\n"
        f"| Strategy | Mean CAGR | Mean Vol | Sharpe (Rf=6.5%) | Max DD | Excess vs Benchmark | Goal Attain | Fills | Findings |\n"
        f"|---|---:|---:|---:|---:|---:|---:|---:|---:|\n{b_rows}\n\n"
        f"## 2. 50-to-500 Account Scaling Profile (Jan 2025)\n\n"
        f"| Accounts | Acct-Sessions | Runtime | Throughput (acct-sess/s) | Peak RSS Mem | p50 / p95 / p99 step | Findings |\n"
        f"|---:|---:|---:|---:|---:|---|---:|\n{sc_rows}\n",
        encoding="utf-8",
    )
    return report


if __name__ == "__main__":
    res = main()
    print("BENCHMARKS_DONE", res["environment"], "2Y_FULL:", res["two_year_2024_2025_baselines_50_accounts"]["full"])
