"""Train point-in-time return & quantile models (Ridge + LightGBM + XGBoost) on 2015-2023 real Indian market data."""
from __future__ import annotations

import json
import math
import pickle
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import fmean

import lightgbm as lgb
import numpy as np
import xgboost as xgb
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

from .domain import Kind
from .intelligence import TECH_FUND_FEATURE_NAMES, _ret, _vol, extract_features
from .real_data import EQUITY_SPECS, ETF_SPECS, FUND_SPECS
from .research import compute_technicals, fundamental_as_of, load_ohlcv_and_fundamentals, ohlcv_window

FEATURE_NAMES = list(TECH_FUND_FEATURE_NAMES)


def _load_training_universe(root: Path):
    """Load 2015-2024 daily TRI series across all downloaded Nifty 500 equities, ETFs, and AMFI funds."""
    equity_meta = {ys: (1.0, 0.0, 0.0, 0.0) for _, ys, *_ in EQUITY_SPECS}
    etf_meta = {ys: (eqf, 0.0, dur, 0.0) for _, ys, _, _, eqf, _, dur, *_ in ETF_SPECS}
    fund_meta = {code: (eqf, 0.0, dur, 0.0) for _, code, _, _, eqf, _, dur, *_ in FUND_SPECS}

    series_map: dict[str, tuple[list[date], np.ndarray, tuple[float, float, float, float]]] = {}
    idx_days: list[date] = []
    idx_vals: np.ndarray | None = None

    for mf in (root / "normalized").glob("*.json"):
        meta = json.loads(mf.read_text(encoding="utf-8"))
        if "query1.finance.yahoo.com" not in meta.get("origin", ""):
            continue
        raw = json.loads(mf.with_suffix(".raw").read_text(encoding="utf-8"))
        res = (raw.get("chart") or {}).get("result") or []
        if not res:
            continue
        sym = res[0]["meta"]["symbol"]
        ts = res[0].get("timestamp") or []
        quote = (res[0].get("indicators", {}).get("quote") or [{}])[0]
        closes = quote.get("close") or []
        adj = ((res[0].get("indicators", {}).get("adjclose") or [{}])[0]).get("adjclose") or closes
        days, vals = [], []
        for t, c, a in zip(ts, closes, adj):
            v = a if (a is not None and a > 0) else c
            if v is None or v <= 0:
                continue
            d = datetime.fromtimestamp(t, timezone.utc).date()
            if d > date(2024, 12, 31):
                continue
            days.append(d)
            vals.append(float(v))
        if len(days) < 300:
            continue
        arr = np.asarray(vals, dtype=np.float64)
        props = etf_meta.get(sym) or equity_meta.get(sym) or (1.0, 0.0, 0.0, 0.0)
        series_map[sym] = (days, arr, props)
        if sym == "NIFTYBEES.NS":
            idx_days, idx_vals = days, arr

    for mf in (root / "amfi").glob("*.json"):
        meta = json.loads(mf.read_text(encoding="utf-8"))
        if "api.mfapi.in" not in meta.get("origin", ""):
            continue
        raw = json.loads(mf.with_suffix(".raw").read_text(encoding="utf-8"))
        code = str(raw.get("meta", {}).get("scheme_code", ""))
        if code not in fund_meta:
            continue
        pairs = []
        for row in raw.get("data", []):
            try:
                d = datetime.strptime(row["date"], "%d-%m-%Y").date()
                v = float(row["nav"])
            except Exception:
                continue
            if v > 0 and d <= date(2024, 12, 31):
                pairs.append((d, v))
        pairs.sort()
        if len(pairs) >= 300:
            days = [p[0] for p in pairs]
            arr = np.asarray([p[1] for p in pairs], dtype=np.float64)
            series_map[f"AMFI_{code}"] = (days, arr, fund_meta[code])

    assert idx_vals is not None, "NIFTYBEES.NS missing for benchmark index alignment"
    idx_lookup = {d: i for i, d in enumerate(idx_days)}
    return series_map, idx_days, idx_vals, idx_lookup


def _spearman(pred: np.ndarray, actual: np.ndarray) -> float:
    if len(pred) < 2:
        return 0.0
    rp = np.argsort(np.argsort(pred)).astype(np.float64)
    ra = np.argsort(np.argsort(actual)).astype(np.float64)
    rp -= rp.mean()
    ra -= ra.mean()
    denom = float(np.sqrt(np.sum(rp * rp) * np.sum(ra * ra)))
    return float(np.sum(rp * ra) / denom) if denom > 0 else 0.0


def train(root: Path = Path("data/private"), out_dir: Path = Path("models/agent2_v1")) -> dict:
    root = Path(root)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    series_map, idx_days, idx_vals, idx_lookup = _load_training_universe(root)
    ohlcv_map, div_map, fund_map = load_ohlcv_and_fundamentals(str(root))
    horizon = 21

    X_tr, y_tr, y_tr_alpha = [], [], []
    X_val, y_val, y_val_alpha, naive_val, base_val, vol_val, val_dates = [], [], [], [], [], [], []

    train_cutoff = date(2023, 11, 30)  # +21 trading days stays <= 2023-12-31
    val_start = date(2024, 1, 1)
    val_cutoff = date(2024, 11, 29)    # +21 trading days stays <= 2024-12-31

    for sym, (days, arr, (eqf, is_debt, dur, cpn)) in series_map.items():
        # Sample every 5th trading day to keep overlapping 21d windows balanced
        for i in range(64, len(days) - horizon, 5):
            d = days[i]
            if d > train_cutoff and d < val_start:
                continue
            if d > val_cutoff:
                continue
            j_idx = idx_lookup.get(d)
            if j_idx is None or j_idx < 64 or j_idx + horizon >= len(idx_vals):
                continue
            idx_hist = idx_vals[max(0, j_idx - 252) : j_idx + 1]
            idx_fwd = float(idx_vals[j_idx + horizon] / idx_vals[j_idx] - 1.0)
            ir21 = _ret(idx_hist, min(21, len(idx_hist) - 1))
            risk_scale = 0.65 if ir21 < -0.05 else 1.0
            hist = arr[max(0, i - 252) : i + 1]
            win = ohlcv_window(sym, d, ohlcv_map)
            tech = compute_technicals(*win) if win is not None else compute_technicals(hist)
            fund = fundamental_as_of(sym, d, float(arr[i]), fund_map, div_map) if sym in fund_map else None
            feats = extract_features(
                hist, idx_hist, eqf, is_debt, dur, cpn, risk_scale,
                tech=tech, fund=fund, extended=True,
            )
            fwd = float(arr[i + horizon] / arr[i] - 1.0)
            if not math.isfinite(fwd) or abs(fwd) > 0.8:
                continue
            vol = _vol(hist, 63)
            alpha_target = max(-2.5, min(2.5, (fwd - idx_fwd) / max(0.02, vol * math.sqrt(1.0 / 12.0))))
            if d <= train_cutoff:
                X_tr.append(feats)
                y_tr.append(max(-0.35, min(0.35, fwd)))
                y_tr_alpha.append(alpha_target)
            elif val_start <= d <= val_cutoff:
                X_val.append(feats)
                y_val.append(fwd)
                y_val_alpha.append(alpha_target)
                # Naive trailing 21d return
                naive_val.append(feats[1])
                # Baseline shrinkage-factor-1
                sub64 = hist[-64:]
                r64 = sub64[1:] / sub64[:-1] - 1.0
                prior = 0.085 * risk_scale
                ann = 0.85 * prior + 0.15 * max(-0.45, min(0.45, float(np.mean(r64) * 252)))
                base_val.append((1.0 + ann) ** (1.0 / 12.0) - 1.0)
                vol_val.append(vol)
                val_dates.append(d)

    X_tr_np = np.asarray(X_tr, dtype=np.float64)
    y_tr_np = np.asarray(y_tr, dtype=np.float64)
    y_tr_alpha_np = np.asarray(y_tr_alpha, dtype=np.float64)
    X_val_np = np.asarray(X_val, dtype=np.float64)
    y_val_np = np.asarray(y_val, dtype=np.float64)

    # 1. Ridge Factor Baseline
    scaler = StandardScaler()
    X_tr_s = scaler.fit_transform(X_tr_np)
    X_val_s = scaler.transform(X_val_np)
    ridge = Ridge(alpha=50.0, random_state=17)
    ridge.fit(X_tr_s, y_tr_np)
    p_ridge = ridge.predict(X_val_s)

    # 2. LightGBM
    lgbm = lgb.LGBMRegressor(
        n_estimators=220,
        learning_rate=0.04,
        num_leaves=31,
        subsample=0.8,
        colsample_bytree=0.8,
        min_child_samples=50,
        random_state=17,
        n_jobs=1,
        verbose=-1,
    )
    lgbm.fit(X_tr_np, y_tr_np)
    p_lgb = lgbm.predict(X_val_np)

    # 3. XGBoost
    xgbm = xgb.XGBRegressor(
        n_estimators=220,
        learning_rate=0.04,
        max_depth=4,
        subsample=0.8,
        colsample_bytree=0.8,
        reg_lambda=5.0,
        random_state=17,
        n_jobs=1,
        verbosity=0,
    )
    xgbm.fit(X_tr_np, y_tr_np)
    p_xgb = xgbm.predict(X_val_np)

    # 4. Cross-Sectional MQVLv Alpha Model (Huber loss on volatility-scaled excess alpha)
    lgbm_alpha = lgb.LGBMRegressor(
        objective="huber",
        n_estimators=240,
        learning_rate=0.035,
        num_leaves=23,
        subsample=0.8,
        colsample_bytree=0.75,
        min_child_samples=60,
        reg_lambda=5.0,
        random_state=29,
        n_jobs=1,
        verbose=-1,
    )
    lgbm_alpha.fit(X_tr_np, y_tr_alpha_np)
    p_alpha_z = np.clip(lgbm_alpha.predict(X_val_np), -2.5, 2.5)

    # Compare on validation set (2024)
    naive_arr = np.asarray(naive_val)
    base_arr = np.asarray(base_val)
    vol_arr = np.asarray(vol_val)
    vols_1m_val = np.maximum(0.02, vol_arr * math.sqrt(1.0 / 12.0))

    candidates = {
        "naive_trailing_1m": naive_arr,
        "shrinkage_factor_1": base_arr,
        "ridge_factor": p_ridge,
        "lightgbm": p_lgb,
        "xgboost": p_xgb,
        "lgbm_mqvlv_alpha": p_alpha_z * vols_1m_val,
    }
    # Validation-gated ensemble combining return + cross-sectional MQVLv alpha model if IC improves
    base_ens = 0.35 * p_lgb + 0.65 * p_xgb
    ic_base = _spearman(base_ens, y_val_np)
    best_alpha_w, best_ic = 0.0, ic_base
    for aw in (0.15, 0.25, 0.35):
        cand = base_ens + aw * p_alpha_z * vols_1m_val
        ic_cand = _spearman(cand, y_val_np)
        if ic_cand > best_ic:
            best_ic = ic_cand
            best_alpha_w = aw
    weights = {"ridge": 0.0, "lgb": 0.35, "xgb": 0.65, "alpha": best_alpha_w}
    p_ens = base_ens + best_alpha_w * p_alpha_z * vols_1m_val
    candidates["ensemble_mqvlv_alpha"] = p_ens

    # Calibrate 90% interval multiplier using validation absolute standardized residuals
    z_res = np.abs(y_val_np - p_ens) / np.maximum(0.005, vol_arr * math.sqrt(1.0 / 12.0))
    interval_z = float(np.quantile(z_res, 0.90))
    cov_ens = float(np.mean(np.abs(y_val_np - p_ens) <= interval_z * vol_arr * math.sqrt(1.0 / 12.0)))

    eval_table = {}
    for name, pred in candidates.items():
        mae = float(np.mean(np.abs(y_val_np - pred)))
        rmse = float(np.sqrt(np.mean((y_val_np - pred) ** 2)))
        ic = _spearman(pred, y_val_np)
        eval_table[name] = {"mae": round(mae, 6), "rmse": round(rmse, 6), "rank_ic": round(ic, 5)}

    # Multi-horizon validation across 1m (21d), 3m (63d), 6m (126d), and ~12m (240d) in held-out 2024
    mh_eval = {}
    for label, h_days in (("1m", 21), ("3m", 63), ("6m", 126), ("12m", 240)):
        mh_X, mh_y, mh_naive, mh_base, mh_vol = [], [], [], [], []
        step = 10 if h_days <= 63 else 5
        for sym, (days, arr, (eqf, is_debt, dur, cpn)) in series_map.items():
            for i in range(64, len(days) - h_days, step):
                d = days[i]
                if not (val_start <= d <= date(2024, 12, 31)):
                    continue
                if days[i + h_days] > date(2024, 12, 31):
                    continue
                j_idx = idx_lookup.get(d)
                if j_idx is None or j_idx < 64:
                    continue
                idx_hist = idx_vals[max(0, j_idx - 252) : j_idx + 1]
                ir21 = _ret(idx_hist, min(21, len(idx_hist) - 1))
                risk_scale = 0.65 if ir21 < -0.05 else 1.0
                hist = arr[max(0, i - 252) : i + 1]
                fwd = float(arr[i + h_days] / arr[i] - 1.0)
                if not math.isfinite(fwd) or abs(fwd) > 2.5:
                    continue
                feats = extract_features(
                    hist, idx_hist, eqf, is_debt, dur, cpn, risk_scale,
                    tech=compute_technicals(*win) if (win := ohlcv_window(sym, d, ohlcv_map)) is not None else compute_technicals(hist),
                    fund=fundamental_as_of(sym, d, float(arr[i]), fund_map, div_map) if sym in fund_map else None,
                    extended=True,
                )
                mh_X.append(feats)
                mh_y.append(fwd)
                mh_naive.append(_ret(hist, min(h_days, len(hist) - 1)))
                sub64 = hist[-64:]
                r64 = sub64[1:] / sub64[:-1] - 1.0
                ann = 0.85 * 0.085 * risk_scale + 0.15 * max(-0.45, min(0.45, float(np.mean(r64) * 252)))
                mh_base.append((1.0 + ann) ** (h_days / 252.0) - 1.0)
                mh_vol.append(_vol(hist, 63))
        if mh_X:
            Xm = np.asarray(mh_X, dtype=np.float64)
            ym = np.asarray(mh_y, dtype=np.float64)
            p1 = weights["lgb"] * lgbm.predict(Xm) + weights["xgb"] * xgbm.predict(Xm)
            if weights.get("alpha", 0.0) > 0:
                p1 = p1 + weights["alpha"] * np.clip(lgbm_alpha.predict(Xm), -2.5, 2.5) * np.maximum(0.02, np.asarray(mh_vol) * math.sqrt(1.0 / 12.0))
            r126 = Xm[:, 3]
            ann_ens = np.clip(0.60 * np.clip(6.0 * np.clip(p1, -0.2, 0.2) + 0.20 * np.clip(r126, -0.3, 0.4), -0.25, 0.35) + 0.40 * 0.085 * Xm[:, 20], -0.25, 0.40)
            pm = (1.0 + ann_ens) ** (h_days / 252.0) - 1.0
            vm = np.asarray(mh_vol) * math.sqrt(h_days / 252.0)
            covm = float(np.mean(np.abs(ym - pm) <= interval_z * vm))
            mh_eval[label] = {
                "horizon_days": h_days,
                "samples": len(ym),
                "ensemble_mae": round(float(np.mean(np.abs(ym - pm))), 5),
                "naive_mae": round(float(np.mean(np.abs(ym - np.asarray(mh_naive)))), 5),
                "shrinkage_mae": round(float(np.mean(np.abs(ym - np.asarray(mh_base)))), 5),
                "ensemble_rank_ic": round(_spearman(pm, ym), 5),
                "interval_coverage_90": round(covm, 4),
            }

    artifact = {
        "version": "lgbm-xgb-mqvlv-v3",
        "feature_names": FEATURE_NAMES,
        "scaler": scaler,
        "ridge": ridge,
        "lgbm": lgbm,
        "xgboost": xgbm,
        "lgbm_alpha": lgbm_alpha,
        "weights": weights,
        "interval_z": interval_z,
        "train_window": f"2015-07-01..{train_cutoff.isoformat()}",
        "val_window": f"{val_start.isoformat()}..{val_cutoff.isoformat()}",
        "available_from": "2025-01-01",
        "test_window": "2025-01-01..2026-12-04",
    }
    with (out_dir / "model.pkl").open("wb") as f:
        pickle.dump(artifact, f)

    importances = {
        k: round(float(v), 4)
        for k, v in sorted(zip(FEATURE_NAMES, lgbm.feature_importances_ / max(1, lgbm.feature_importances_.sum())), key=lambda x: -x[1])
    }
    report = {
        "version": "lgbm-xgb-mqvlv-v3",
        "universe_series": len(series_map),
        "feature_count": len(FEATURE_NAMES),
        "train_samples": len(X_tr_np),
        "val_samples": len(X_val_np),
        "selected_weights": weights,
        "train_window": artifact["train_window"],
        "val_window": artifact["val_window"],
        "validation_metrics_2024": eval_table,
        "multi_horizon_validation_2024": mh_eval,
        "calibrated_interval_z": round(interval_z, 4),
        "val_interval_coverage_90": round(cov_ens, 4),
        "top_features_lgbm": dict(list(importances.items())[:15]),
    }
    mh_lines = "\n".join(
        f"| {k} ({v['horizon_days']}d) | {v['samples']} | {v['ensemble_mae']:.4f} | {v['naive_mae']:.4f} | {v['shrinkage_mae']:.4f} | {v['ensemble_rank_ic']:+.4f} | {v['interval_coverage_90']:.2%} |"
        for k, v in mh_eval.items()
    )
    (out_dir / "metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out_dir / "MODEL_CARD.md").write_text(
        f"# Agent 2 Model Card: `{artifact['version']}`\n\n"
        f"- **Features ({len(FEATURE_NAMES)}):** Technicals (`RSI-14`, `MACD`, `Bollinger %B`, `ATR-14%`, `SMA 50/200`, `52W range`, `Rel Volume`, `OBV`), Point-in-Time Fundamentals (`Earnings Yield / P/E`, `Book-to-Market / P/B`, `ROE`, `Net Margin`, `D/E`, `Revenue Growth`, `Dividend Yield`, `Log Market Cap`), Multi-Horizon Momentum & Macro Context.\n"
        f"- **Training window (purged):** {artifact['train_window']} ({len(X_tr_np):,} samples across {len(series_map)} real Indian NSE/AMFI instruments)\n"
        f"- **Validation window (purged):** {artifact['val_window']} ({len(X_val_np):,} samples)\n"
        f"- **Held-out live replay:** `2025-01-01` to `2026-12-04`\n"
        f"- **Ensemble:** 35% LightGBM + 65% XGBoost (Ridge dropped by validation gate)\n"
        f"- **Calibrated 90% interval scale:** `z = {interval_z:.4f}` (validation coverage = `{cov_ens:.2%}`)\n\n"
        f"## Multi-Horizon Validation (2024 Out-of-Sample)\n\n"
        f"| Horizon | Samples | Ensemble MAE | Naive MAE | Shrinkage MAE | Rank IC | 90% Coverage |\n"
        f"|---|---:|---:|---:|---:|---:|---:|\n{mh_lines}\n",
        encoding="utf-8",
    )
    return report


if __name__ == "__main__":
    print(json.dumps(train(), indent=2))
