# Agent 2 Model Card: `lgbm-xgb-mqvlv-v3`

- **Features (43):** Technicals (`RSI-14`, `MACD`, `Bollinger %B`, `ATR-14%`, `SMA 50/200`, `52W range`, `Rel Volume`, `OBV`), Point-in-Time Fundamentals (`Earnings Yield / P/E`, `Book-to-Market / P/B`, `ROE`, `Net Margin`, `D/E`, `Revenue Growth`, `Dividend Yield`, `Log Market Cap`), Multi-Horizon Momentum & Macro Context.
- **Training window (purged):** 2015-07-01..2023-11-30 (161,720 samples across 457 real Indian NSE/AMFI instruments)
- **Validation window (purged):** 2024-01-01..2024-11-29 (20,546 samples)
- **Held-out live replay:** `2025-01-01` to `2026-12-04`
- **Ensemble:** 35% LightGBM + 65% XGBoost (Ridge dropped by validation gate)
- **Calibrated 90% interval scale:** `z = 1.7965` (validation coverage = `89.93%`)

## Multi-Horizon Validation (2024 Out-of-Sample)

| Horizon | Samples | Ensemble MAE | Naive MAE | Shrinkage MAE | Rank IC | 90% Coverage |
|---|---:|---:|---:|---:|---:|---:|
| 1m (21d) | 10440 | 0.0833 | 0.1206 | 0.0833 | +0.0463 | 90.77% |
| 3m (63d) | 8268 | 0.1555 | 0.2451 | 0.1586 | +0.1088 | 88.24% |
| 6m (126d) | 10953 | 0.2468 | 0.3969 | 0.2510 | -0.0167 | 84.27% |
| 12m (240d) | 475 | 0.3135 | 0.5283 | 0.3283 | +0.2741 | 84.63% |
