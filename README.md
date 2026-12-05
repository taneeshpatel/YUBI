# AEGIS — Autonomous, Predictive & Compliance-Constrained Portfolio Management

**VIT x Yubi Engineering Campus Challenge — Problem 5: Autonomous Portfolio Management System**

**AEGIS** translates simple client preferences (**investment amount**, **strategy preset / risk tolerance**, **investment horizon**, and optional risk limits) into continuous, compliance-checked, multi-asset portfolio management across Indian equities, ETFs, AMFI mutual funds, sovereign G-Secs, corporate bonds, and cash.

---

## One-Command Execution (< 3 Minutes, Offline Reproducible)

Run the full 50-account, 523-session sample evaluation end-to-end offline (no API keys or `data/private/` required):

```bash
pip install -r requirements.txt && python -m aegis.replay --market synthetic --output runs/sample
```

Or via `Makefile` / Docker:

```bash
make run                                          # Verified runtime: ~18.4s (< 3 min gate)
docker build -t aegis . && docker run --rm aegis python -m aegis.replay --market synthetic --output runs/sample
docker compose up --build                         # Starts Customer + Admin portal at http://127.0.0.1:8765/
```

---

## Repository Structure

```text
YUBI/
├── README.md                  # Execution flow, architecture, and reproducibility commands
├── SUBMISSION.md              # Technical submission write-up (<= 800 words, challenge template)
├── AI_AUDIT_LOG.md            # Mandatory AI assistance & bug-diagnosis audit log
├── Dockerfile                 # Reproducible Python 3.13-slim production container
├── compose.yaml               # Local portal service + healthcheck configuration
├── pyproject.toml             # PEP 621 package manifest & exact pinned dependencies
├── requirements.txt           # Exact pinned runtime & ML dependencies
├── Makefile                   # One-command run, test, train, benchmarks, and backup targets
├── aegis/                     # Modular core package (domain, data, 7 agents, gateway, ledger, web API)
├── frontend/                  # React + TypeScript portal source (compiled to aegis/static/app.js)
├── tests/                     # 42 automated unit, contract, invariant, adversarial & ML tests
├── models/agent2_v1/          # Trained lgbm-xgb-mqvlv-v3 weights, metrics.json & MODEL_CARD.md
├── benchmarks/                # Reproducible baseline, ablation, stress & 10x scaling scripts/reports
├── scripts/                   # Fundamentals fetcher & SQLite backup/restore verification drill
└── docs/                      # Architecture contracts, ADRs, threat model & data dictionary
```

---

## Seven-Agent Architecture & Execution Flow

One shared market intelligence layer feeds isolated per-account SQLite double-entry ledgers:

```text
Client Inputs -> Mandate Compiler -> Agent 6 (Macro) -> Agent 2 (MQVLv + Tech/Fund Forecasts)
      -> Agent 1 (Constrained Optimizer) -> Agent 7 (Predictive Risk)
      -> Agent 5 (Deterministic Compliance Gateway Authorize -> Execute)
      -> Ledger -> Agent 3 (Surveillance) -> Agent 4 (Recovery & Exit)
```

1. **Agent 6 (`aegis/intelligence.py`):** Point-in-time macro regimes (`neutral` / `defensive`), statistical regime probabilities, policy-rate signals (`Release.available <= snap.day`), and schema-validated `NewsEvent` severity.
2. **Agent 2 (`aegis/intelligence.py`, `aegis/research.py`, `aegis/train.py`):** `43`-feature **MQVLv + Volatility-Managed + Technical (`RSI-14`, `MACD`, `BB %B`, `ATR`, `SMA 50/200`, `OBV`) + Point-in-Time Fundamental (`P/E`, `P/B`, `ROE`, `Net Margin`, `D/E`, `Rev Growth`, `Div Yield`)** ensemble (`35% LightGBM + 65% XGBoost + 0.35 Huber MQVLv Alpha`, `lgbm-xgb-mqvlv-v3`), with automatic `shrinkage-factor-1` fallback offline.
3. **Agent 1 (`aegis/allocation.py`):** Constrained long-only portfolio construction (`equity_cap`, `issuer_cap`, `sector_cap`, `cash_floor`, `min_rating`, `max_maturity`, look-through exposure; supports `full`, `mv`, `hrp`, `momentum`, `periodic`, `buy-hold`).
4. **Agent 7 (`aegis/risk.py`):** Seeded block-bootstrap Monte Carlo (`var95`, `cvar95`, shrinkage covariance, VaR backtest, `+200bp` rate shock, equity crash, credit default, liquidity shocks, and horizon goal probability).
5. **Agent 5 (`aegis/gateway.py`, `aegis/policy.py`):** Deterministic, fail-closed pre-authorization and atomic SQLite execution binding proposal hash, account version, mandate version, `price > 0`, expiry, and `reduces()` passive-breach remediation. No ML model or UI layer can mutate holdings directly.
6. **Agent 3 (`aegis/surveillance.py`):** TWR vs MWR tracking, rolling benchmark persistence (`observe` / `warn` / `investigate`), drawdown checks, and deduplicated alerts.
7. **Agent 4 (`aegis/recovery.py`):** Counterfactual hold-vs-rebalance scoring net of fees, turnover-guarded idle-cash deployment (`0d` uninvested / `3d` >35% cash / `10d` normal cooldown), emergency downgrade override, and maturity exit.

See [ARCHITECTURE_AND_CONTRACTS.md](docs/ARCHITECTURE_AND_CONTRACTS.md) and [DATA_COVERAGE_AND_DICTIONARY.md](docs/DATA_COVERAGE_AND_DICTIONARY.md) for full schemas and provenance.

---

## Commands & Verification

- `python -m unittest discover -v` (`make test`) — Runs all `42` unit, invariant, adversarial (`test_17`), ML/point-in-time (`test_18`), and regression (`test_19`) tests (`test_18`'s private real-bundle test skips automatically when `data/private/` is absent).
- `python -m aegis.replay --market synthetic --output runs/sample` (`make run`) — Offline 50-account, 523-session replay (`< 3 min` gate).
- `python -m benchmarks.run_benchmarks` (`make benchmarks`) — Baselines, ablations, synthetic stress scenarios, and 50-to-500 account scaling profile.
- `python -m scripts.backup_restore_drill` (`make backup`) — Online SQLite backup/restore SHA-256 and audit parity verification.
- `python -m uvicorn aegis.web:create_app --factory --host 127.0.0.1 --port 8765` (`make web`) — Customer & Admin Portal (`http://127.0.0.1:8765/`), `/health`, `/metrics` (Prometheus), `/api/v1/research`, `/api/v1/admin/overview`, and `/api/v1/audit`.
