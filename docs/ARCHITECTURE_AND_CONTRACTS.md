# AEGIS Architecture Decisions, Domain Contracts & Policy Specification

## 1. Seven-Agent Ownership & Execution Flow

One shared market intelligence layer feeds isolated per-account state:

1. **Agent 6 (`aegis/intelligence.py` - Macro Intelligence):** Produces dated macro regimes (`expansion`, `normal`, `tightening`, `stress`), regime probabilities, rate/inflation signals, and validated news shock severities aligned by availability timestamp (`available <= snap.day`).
2. **Agent 2 (`aegis/intelligence.py` + `aegis/train.py` - Investment Intelligence):** Produces multi-horizon (`1`, `3`, `6`, `12` month) total-return forecasts, calibrated uncertainty bands (`lo`, `mean`, `hi`), confidence scores, and rationales per eligible instrument. Shared across accounts per `(day, model_version)`.
3. **Agent 1 (`aegis/allocation.py` - Strategic Allocation):** Solves portfolio weights over eligible instruments under mandate constraints (equity cap, issuer cap, sector cap, cash floor, credit floor, maturity horizon, diversification, lot rounding).
4. **Agent 7 (`aegis/risk.py` - Predictive Risk):** Independent risk quantification via shrinkage-style block-bootstrap simulation, historical VaR/CVaR, drawdown, stress scenarios (`equity_crash`, `rate_200bp`, `credit_spread`), and horizon goal probability.
5. **Agent 5 (`aegis/gateway.py` + `aegis/policy.py` - Compliance Guardian):** Deterministic, fail-closed trade authorization binding proposal hash, account version, policy version, market snapshot date, quantity, and expiry. Never bypassed by any model or agent.
6. **Agent 3 (`aegis/surveillance.py` - Surveillance):** Tracks time-weighted vs money-weighted returns, benchmark-relative persistence (`observe`, `warn`, `investigate`), drawdown, credit downgrades, and stale-price alerts with deduplication and cooldowns.
7. **Agent 4 (`aegis/recovery.py` - Recovery & Exit):** Diagnoses alerts, compares `HOLD` counterfactual against targeted remediation / defensive shift / full rebalance net of costs and turnover, respects no-trade bands/cooldowns unless an emergency downgrade/breach occurs, and implements maturity glide paths.

Execution path per trading session:
`Client Mandate -> Agent 6 (Macro) -> Agent 2 (Forecasts) -> Agent 1 (Allocation) -> Agent 7 (Risk) -> Agent 5 (Gateway Authorize -> Execute) -> Ledger -> Agent 3 (Surveillance) -> Agent 4 (Recovery) -> Agents 1/2/7/5`.

## 2. Architecture Decision Records (ADRs)

| ID | Decision | Rationale |
|----|----------|-----------|
| **ADR-001** | Integer minor units (`paise` / `int`) + canonical decimal quantities or exact float-free money inside gateway/ledger | Eliminates floating-point drift in double-entry cash, fees, realized PnL, and reservation checks; SQLite enforces integer money consistency. |
| **ADR-002** | Single shared market intelligence cache per session (`day`, `model_version`) + strictly account-scoped portfolios | Keeps 7 agents lightweight (not 7N processes), prevents cross-account leakage, and allows sub-second 50-to-500 account scaling. |
| **ADR-003** | Fail-closed deterministic Compliance Gateway separate from ML/LLM layers | No ML model, heuristic, or prompt injection can authorize a breach; missing data, stale snapshots, altered cash, or unknown assets return `Rejected` or `rejected:STALE_APPROVAL`. |
| **ADR-004** | Passive breaches reported separately from unauthorized executions | Market moves or credit downgrades can push an existing holding over policy caps (`passive_breach`); gateway blocks worsening trades while permitting risk-reducing remediation (`reduces()`). |
| **ADR-005** | Validation-gated ML ensemble (`LightGBM + XGBoost`, Ridge excluded after negative out-of-sample Rank IC) | Ensembles only models that improve held-out 2024 Rank IC; applies quantile conformal calibration (`z=1.7922` for 90% nominal coverage). |
| **ADR-006** | SQLite WAL + append-only `journal_entries` + deterministic `run_sha256` replay | Enables zero-dependency single-node deployment, crash-safe atomic order->fill transactions, idempotent `execute()`, and bit-exact audit verification (`audit.verify()`). |

## 3. Financial Glossary & Contract Semantics

- **Available vs Reserved vs Unsettled Cash (`Ledger`):** Buy proposals reserve notional + brokerage fee (`>= 0`); sells credit unsettled proceeds (`settle` days T+1/T+2) released on settlement day before becoming spendable cash.
- **Corporate Actions (`Ledger.lifecycle` / `Market.ticks`):**
  - *Dividend / Coupon:* Credited directly to cash on ex-date / coupon schedule (`coupon_due`), recorded as ledger flow.
  - *Split / Bonus:* Adjusts share count and per-unit market price symmetrically; unadjusted executable prices are preserved per session while split-adjusted total return drives ML features.
  - *Maturity / Redemption:* Fixed-income instruments (`gsec`, `bond`, `tbill`) redeem at par/maturity value on `maturity <= day` and transition proceeds into cash.
- **Time-Weighted Return (TWR) vs Money-Weighted Return (MWR):** TWR links daily sub-period returns stripped of external deposits/withdrawals to evaluate strategy skill; MWR (IRR-like net capital return) reflects actual investor rupee experience.
- **Hard Trade Constraints vs Risk Review Thresholds:**
  - *Hard Constraints (`aegis/policy.py`, `aegis/gateway.py`):* Asset allowlist, minimum credit rating, max equity %, max single-issuer %, max sector %, cash floor %, max maturity, negative cash prohibition, non-negative shorting prohibition, stale snapshot check. Enforced unconditionally at authorization AND fill time.
  - *Risk Review Thresholds (`aegis/risk.py`, `aegis/surveillance.py`):* 95% VaR/CVaR estimates, equity crash / +200bp rate shock / credit spread stress loss, target goal attainment probability, drawdown triggers (`> 8%`), persistent underperformance bands. Trigger Agent 3 alerts and Agent 4 counterfactual recovery evaluations without falsifying compliance guarantees.

## 4. Core Typed Domain Entities (`aegis/`)

- `Instrument` (`domain.py`): `symbol`, `name`, `kind` (`equity`, `etf`, `fund`, `gsec`, `bond`, `tbill`), `sector`, `issuer`, `rating`, `maturity`, `coupon`, `duration`, `expense`, `lot`, `settle`, `liquidity`, `proxy`.
- `Tick` & `MarketSnapshot` (`market.py`): `day`, `prices`, `volumes`, `stale`, `ratings`, `changes`, `coupons`, `yields`, `events`, `benchmarks`.
- `Mandate` (`mandates.py`): `account`, `capital`, `target`, `tolerance`, `horizon`, `start`, `liquidity`, `capacity`, `equity_cap`, `issuer_cap`, `sector_cap`, `cash_floor`, `min_rating`, `max_maturity`, `allowed`, `version`, `policy_version`, `infeasible`.
- `Macro`, `Forecast`, `Allocation`, `RiskReport`, `Proposal`, `Decision`: Typed dataclasses linking `day`, `model_version`, `confidence`, bounded bounds (`lo`, `mean`, `hi`), `digest`/`id`, and structured reason codes (`reasons`).
- SQLite Ledger Schema (`ledger.py`): `accounts`, `cash_flows`, `orders`, `fills`, `journal`, `alerts`, `traces`, `snapshots`, `rejections` (with `FOREIGN KEY(account) REFERENCES accounts(account)` and deterministic `UNIQUE` / `PRIMARY KEY` constraints).

## 5. Policy Specification & Replay Semantics

- **Rating Order (`policy.DEBT`):** `SOV > AAA > AA+ > AA > A+ > A`. Any downgrade pushing held bond below `mandate.min_rating` marks a passive breach; buys in non-compliant credit are rejected (`CREDIT_RATING`), while sells/reductions pass `reduces()`.
- **Look-Through Exposure:** Mutual funds and ETFs with `proxy` contribute look-through equity/sector weight alongside direct equities when computing `equity_cap` and `sector_cap`.
- **Execution Order & Anti-Leakage:** For session day $t$, only `Release.available <= t`, `NewsEvent.published <= t`, and `Tick` prices up to $t$ enter Agent 6/2/1/7/5; authorized orders on decision $t$ execute only on `t+1` (next eligible trading session) in `replay.run()` to eliminate same-close look-ahead bias.

## 6. Threat Model & Security Controls

| Threat | Mitigation |
|--------|-----------|
| **Direct LLM / ML execution bypass** | Only `Gateway.execute()` mutates holdings/orders; no agent or API endpoint exposes raw SQL or direct position mutation. |
| **Untrusted news / prompt injection** | `aegis/intelligence.py` parses `NewsEvent` with typed category/severity allowlist (`downgrade`, `inflation`, `rate_hike`, `liquidity`, `rally`); raw headline text is never executed as code or instructions. |
| **Stale / replayed / forged order approval** | `Proposal.id` hashes `(account, day, symbol, quantity, snapshot_digest, mandate_version, cash_fingerprint)`; `execute()` re-verifies proposal ID, expiry, cash sufficiency, and locks account row inside SQLite transaction. |
| **Future data leakage** | Point-in-time filters require `available <= decision_day` and `published <= decision_day`; verified by adversarial future-injection tests (`tests/test_18_point_in_time_and_ml.py`). |
| **Cross-account access** | FastAPI dependencies scope queries by authenticated `user`; role `admin` required for multi-account `/api/v1/audit` and `/api/v1/admin/overview`. |
