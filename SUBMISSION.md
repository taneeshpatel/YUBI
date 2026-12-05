# AEGIS — Technical Submission Report

- **Submission Header:** Problem 5 – Autonomous Portfolio Management System
- **Candidate Name:** Taneesh Mukesh Patel
- **Institution & Roll Identifier:** Vellore Institute of Technology | 23BAI10059
- **GitHub Repository Link:** https://github.com/taneeshpatel/YUBI.git
- **Target Commit Hash:** `f57430b0e7859d8c663e6e4577337b9e9b584eb8` (frozen codebase commit on `main`)

## 1. Problem Definition
Retail wealth platforms burden users with manual asset allocation, macro tracking, credit screening, and rebalancing. AEGIS converts client preferences—capital, risk tolerance, and horizon—into continuous, compliance-checked, multi-asset portfolio management across 50 accounts over two-year Indian market replays with zero compliance breaches or unsuitable trades.

## 2. Solution Approach with Use Case
1. **Onboarding (`aegis/mandates.py`):** Preferences compile into versioned `Mandate` rules (equity, issuer, sector, credit `SOV >= AAA >= AA+ >= AA >= A+ >= A`, liquidity, loss-capacity, maturity caps), auto-deriving a feasible benchmark without expected-interest clutter. Above-ceiling API targets fail explicitly (`feasible=False`).
2. **Execution:** Seven agents manage NSE equities, ETFs, AMFI funds, G-Secs, and bonds (`2023-08-01..2026-12-04`, `32` instruments, `395` FRED releases, `39` BSE/GDELT events).
3. **Trade-off Rationale:** Strict suitability caps prioritize safety over return chasing; tiered cash-deployment cooldowns (`0d/3d/10d`) prevent churn.

## 3. User Interface Design
Built in FastAPI, SQLite, and React/TypeScript (`frontend/src/main.tsx`), the Groww/Zerodha customer portal provides one-click presets (`Growth`, `Balanced`, `Conservative`, `Short-Term`), capital/horizon chips, and a centered `+ New Account` modal. Dashboards show NAV, cost basis, day/total P&L, benchmark chart, allocation donut, holdings, Research (`RSI-14`, `MACD`, `BB %B`, `SMA 50/200`, `P/E`, `P/B`, `ROE`, `D/E`), tradebook, agent traces, stress metrics, cash flows, and pause controls. Admin Overview shows all 50+ accounts, rejections, baselines, `/api/v1/audit`, and `/metrics`.

## 4. System Architecture & Technical Approach
One shared market intelligence layer feeds isolated per-account SQLite double-entry ledgers (`aegis/workflow.py`):
- **Agent 6 (Macro):** Combines threshold rules (`INDEX` drawdown, policy rate changes, schema-validated `NewsEvent`s) with statistical volatility/trend regime probabilities.
- **Agent 2 (Investment):** `43`-feature **MQVLv (Momentum, Quality, Value, Low-Volatility) + Volatility-Managed + Technical + Point-in-Time Fundamental** ensemble (`35% LightGBM + 65% XGBoost + 0.35 Huber MQVLv Alpha`, `lgbm-xgb-mqvlv-v3`; Ridge excluded after `-0.00095` 2024 Rank IC), falling back to `shrinkage-factor-1` offline.
- **Agent 1 (Allocation):** Constrained long-only optimizer with look-through sector/issuer bounds (`full`, `mv`, `hrp`, `momentum`, `periodic`, `buy-hold`).
- **Agent 7 (Risk):** Seeded block-bootstrap Monte Carlo (`var95`, `cvar95`, shrinkage covariance, VaR backtest, `+200bp` rate shock, equity crash, credit default, liquidity shocks, goal probability).
- **Agents 3 & 4 (Surveillance & Recovery):** TWR vs MWR, persistence escalation (`observe/warn/investigate`), cooldown alerts, counterfactual hold-vs-rebalance, and `t -> t+1` execution.

## 5. Invariants, Concurrency & Edge Conditions
**Agent 5** (`aegis/gateway.py`) is deterministic and fail-closed; models never write holdings. Proposals hash account version, mandate version, snapshot ID, quantity, and expiry. `Gateway.authorize()` enforces single pending reservation (`ORDER_RESERVED`); `Gateway.execute()` verifies `price > 0`, integer-paise cash, and `policy.violations()` under a SQLite transaction, rejecting cash races (`rejected:STALE_APPROVAL`) and returning `"duplicate"` idempotently. Passive breaches freeze worsening buys while permitting `reduces()` sells. Auth enforces `Bearer` tokens, case-insensitive signup uniqueness, and `429` throttling. All `42` unit/invariant/adversarial/ML/regression tests (`tests/`) pass.

## 6. Empirical Benchmarks & Performance Metrics
Measured on `Windows 11, Python 3.13.3, 20 vCPUs, Rf=6.5%` (`benchmarks/report.json`, repeat `run_sha256` match `True`):
- **2Y Real Replay (`2024–2025`, 50 accounts):** `full` delivered `9.95%` mean CAGR (`10.73%` median), `5.02%` vol, `0.4862` Sharpe, `2.99` Sortino, `4.39%` max DD, `+14.91%` excess, `78.7%` goal attainment, `1,382` fills, `0` findings (`178` passive episodes, `1` open, max `44d`).
- **Baselines (CAGR / Sharpe):** `mv` `9.22%/0.2576`, `momentum` `8.96%/0.2181`, `periodic` `6.76%/-0.5038`, `buy-hold` `4.05%/-2.8838`, `hrp` `3.71%/-3.8225` (`0` findings).
- **Ablations:** `no_macro` `9.48%` (`4.54%` DD), `no_ml` `9.87%`, `no_recovery` `0.00%` (`0` fills).
- **Stress Shocks & ML Validation:** `-20%` crash, `+200bp` rate shock, downgrade, liquidity drought all had `0` findings. `lgbm-xgb-mqvlv-v3` achieved `+0.04828` 1m / `+0.1088` 3m / `+0.2741` 12m Rank IC (`89.93%` 90% coverage).
- **Offline `make run` & Backup Drill:** `50` accounts x `523` sessions finished in `18.444s` (`<3m` gate; `905` fills, `0` findings). Backup/restore SHA-256 matched (`1,928` fills, `0` findings).

## 7. Trade-Off Analysis & Scalability Limits
SQLite WAL + shared per-session intelligence cache eliminates multi-process memory bloat, trading concurrent multi-writer scale for strict single-node serializability. In Jan 2025 scaling (`50 -> 500` accounts), throughput doubled (`300.8 -> 624.2` acct-sessions/sec; `3.823s -> 18.425s`, `p50=1.456ms`, `p99=3.526ms`) while peak RSS rose only `+2.41 MB` (`805.85 -> 808.26 MB`). At `10x+` concurrent portal load, SQLite write locks become the bottleneck—resolved cleanly by swapping `Ledger` to PostgreSQL with partitioned per-account advisory locks.

## 8. AI Assistance Audit Log (Mandatory)
Tools used: **OpenAI Codex CLI** (initial scaffolding) and **Google Antigravity / Gemini** (ML pipeline, portal UI, benchmarks, testing). Bugs caught & fixed ([AI_AUDIT_LOG.md](AI_AUDIT_LOG.md)): (1) AI-generated `Gateway.check()` accepted `price <= 0` ticks — added `INVALID_PRICE` check; (2) removing recovery cooldown caused `+41%` turnover churn — replaced with `0d/3d/10d` cash-tiered cooldowns; (3) post-replay mandate edits stamped final market day, stranding `fill: null` — added `repair_uninvested()`.
