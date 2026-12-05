# AEGIS Data Coverage Report & Data Dictionary

## 1. Raw Acquisition Inventory (`data/private/`)

All raw payloads were downloaded idempotently via content-addressed storage (`aegis/ingest.py`) with paired `.json` provenance manifests recording `sha256`, `bytes`, `fetched_at`, `source_url`, and license metadata.

- **Total Local Private Store (`data/private/`):** `5,466` files (`3,202.75 MB`), including `2,699` SHA-256 verified payload files across `12` registered source buckets plus normalized SQLite (`nse_daily.sqlite`) and the point-in-time normalized bundle (`real_bundle/`).
- **SHA-256 Integrity Status:** `0` checksum or byte-length errors.

| Bucket | Manifest JSON Files | Primary Content |
|---|---|---|
| `actions` | 40 | NSE equity dividends, splits, bonuses, corporate events |
| `amfi` | 139 | AMFI Direct Growth & Liquid mutual fund historical NAVs |
| `benchmarks` | 31 | Nifty 50 (`^NSEI`), Nifty Bank, Nifty Next 50, G-Sec/index benchmarks |
| `constituents` | 18 | Index constituent lists and sector classifications |
| `fund-holdings` | 371 | AMC scheme holdings, AUM, expense ratios, category metadata |
| `macro` | 191 | RBI DBIE / FRED India policy rates, 10Y G-Sec yield, CPI inflation, INR/USD FX, Brent crude |
| `news` | 143 | BSE Reg 30 credit rating / corporate filings + dated GDELT 2.0 financial events |
| `normalized` | 1,419 | Cleaned intermediate Equity, ETF, Fund & Bond parquet/CSV extracts |
| `nse` | 4 | NSE equity/ETF daily BhavCopy & `nse_daily.sqlite` |
| `ratings` | 356 | BSE / CRA dated rating actions (`SOV`, `AAA`, `AA+`, `AA`, `A+`) |
| `terms` | 17 | BSE Debt BhavCopy bond ISIN, coupon, maturity, yield, security descriptors |
| `wdi-cpi` | 1 | World Bank WDI / India CPI historical series |

## 2. Active Normalized Replay Bundle (`data/private/real_bundle/`)

Because historical Indian single-name corporate bond liquidity and pre-2023 NSE constituent archives contain gaps, the active multi-asset replay universe restricts execution strictly to verified point-in-time instruments without fabricating missing quotes (`Phase 01` disclosure rule):

- **Date Range:** `2023-08-01` to `2026-12-03` (`873` weekday trading sessions; `27,887` price observations in `prices.csv`, `1,774.5 KB`).
- **Held-Out Evaluation Windows:** `2024-01-01..2025-12-31` (2-year replay, `523` sessions) and `2025-01-01..2025-12-31` (1-year portal replay, `261` sessions).
- **Instrument Breakdown (`32` instruments in `instruments.json`, `10.8 KB`):**
  - `16` Nifty 50 Equities (split-free over replay window across Financial Services, IT, Energy, Consumer, Auto, Healthcare, Metals, Telecom, Infrastructure)
  - `7` NSE ETFs (including `INDEX` total-return proxy / `NIFTYBEES`, `GOLDBEES`, `BANKBEES`, `LIQUIDBEES`, sectoral ETFs)
  - `4` AMFI Direct Growth Mutual Funds (Large Cap, Flexi Cap, Liquid, Short Duration Debt)
  - `2` Sovereign Government Securities (`gsec`, `SOV` rating)
  - `3` Investment-Grade Corporate Bonds (`bond`, `AAA` / `AA+` rating, coupon/maturity metadata)
- **Macro Releases (`releases.json`, `66.7 KB`):** `395` dated macro releases starting `2015-02-02` (FRED / OECD India Immediate Policy Rate `IRSTCI01INM156N`, 10Y G-Sec Yield, CPI Inflation YoY, FX INR/USD, Crude).
- **Dated Event Stream (`news.json`, `4.8 KB`):** `39` BSE Regulation 30 & GDELT dated news/rating events starting `2023-08-31` with `published`, `source`, `category`, `severity`, `symbol` / `sector`.
- **Data Quarantine Count:** `0` unquarantined invalid rows in `real_bundle` (`python -m aegis.real_data`).

## 3. Point-in-Time Layers & Offline Sample Fallback

| Layer | Location | Guarantee |
|---|---|---|
| **Bronze (Raw)** | `data/private/<source>/` (gitignored, content-addressed) | Immutable raw downloads + SHA-256 + `source_url` + `fetched_at` |
| **Silver (Normalized)** | `data/private/real_bundle/` | Weekday-aligned OHLC/NAV/Yield series, ISIN/symbol map, quarantine of invalid/impossible prices, split/coupon reconciliation |
| **Gold (Features / Inference)** | `aegis/intelligence.py`, `aegis/train.py` | Causal trailing windows (`ret_5d`, `ret_21d`, `ret_63d`, `ret_126d`, `vol_21d`, `vol_63d`, `drawdown_63d`, macro regime/rate spreads) with zero look-ahead |
| **Offline CI / Docker Fixture** | `aegis.market.sample_market()` | Deterministic synthetic Indian multi-asset market used automatically when `data/private/real_bundle/` is absent (`AEGIS_MARKET_MODE=auto`), keeping tests and `make run` 100% offline & under 3 minutes |

## 4. Data Dictionary (`real_bundle`)

- **`prices.csv`**: `day` (`YYYY-MM-DD`), `symbol` (`str`), `price` (`float`, INR NAV/close), `volume` (`float`), `yield_pct` (`float`, bond/gsec YTM), `stale` (`0|1`), `rating` (`SOV|AAA|AA+|AA|A+|A`).
- **`instruments.json`**: `symbol`, `name`, `kind` (`equity|etf|fund|gsec|bond`), `sector`, `issuer`, `rating`, `maturity` (`YYYY-MM-DD|null`), `coupon` (`float`), `duration` (`float`), `expense` (`float`), `lot` (`int`), `settle` (`int`), `liquidity` (`float`), `proxy` (`str|null`).
- **`releases.json`**: `series` (`str`), `value` (`float`), `available` (`YYYY-MM-DD`), `source` (`str`).
- **`news.json`**: `published` (`YYYY-MM-DD`), `source` (`str`), `category` (`str`), `severity` (`1..5`), `symbol` (`str|null`), `sector` (`str|null`), `headline` (`str`).

## 5. License & Redistribution Register

Raw vendor/exchange files stored in `data/private/` are excluded via `.gitignore` and `.dockerignore` for external redistribution. Public evaluation builds use either local mounted `data/private/` (read-only Docker volume `./data/private:/app/data/private:ro`), trained model weights in `models/agent2_v1/`, or deterministic fixtures (`aegis.market.sample_market()`).
