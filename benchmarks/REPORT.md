# AEGIS Measured Benchmarks & Scaling Report

- **Market Source:** Real Indian market · NSE / AMFI / BSE (2024–2026)
- **Declared Environment:** Python 3.13.3, Windows 11, 20 vCPUs
- **Repeat Run `run_sha256` Match:** `True` (`9002288b097c1e2a5f1981c1f77b0216214426dfc672befeedc1eab94367d62b`)

## 1. Two-Year Held-Out Baseline Comparison (2024–2025, 50 Accounts)

| Strategy | Mean CAGR | Mean Vol | Sharpe (Rf=6.5%) | Max DD | Excess vs Benchmark | Goal Attain | Fills | Findings |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `full` | 9.95% | 5.02% | 0.4862 | 4.39% | +14.91% | 78.7% | 1382 | 0 |
| `mv` | 9.22% | 5.01% | 0.2576 | 4.69% | +13.26% | 76.6% | 2145 | 0 |
| `hrp` | 3.71% | 1.00% | -3.8225 | 0.60% | +0.81% | 2.1% | 834 | 0 |
| `momentum` | 8.96% | 4.99% | 0.2181 | 4.29% | +12.59% | 80.8% | 887 | 0 |
| `periodic` | 6.76% | 2.64% | -0.5038 | 2.08% | +7.57% | 72.3% | 720 | 0 |
| `buy-hold` | 4.05% | 1.56% | -2.8838 | 1.24% | +1.59% | 23.4% | 198 | 0 |

## 2. 50-to-500 Account Scaling Profile (Jan 2025)

| Accounts | Acct-Sessions | Runtime | Throughput (acct-sess/s) | Peak RSS Mem | p50 / p95 / p99 step | Findings |
|---:|---:|---:|---:|---:|---|---:|
| 50 | 1150 | 3.823s | 300.8 | 805.85 MB | 1.454 / 2.846 / 3.305 ms | 0 |
| 150 | 3450 | 6.931s | 497.8 | 805.85 MB | 1.431 / 2.93 / 3.425 ms | 0 |
| 300 | 6900 | 11.687s | 590.4 | 805.85 MB | 1.421 / 2.991 / 3.454 ms | 0 |
| 500 | 11500 | 18.425s | 624.2 | 808.26 MB | 1.456 / 3.032 / 3.526 ms | 0 |
