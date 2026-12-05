"""Shared daily market context and versioned instrument forecasts."""
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from math import exp, log, sqrt
from pathlib import Path
import pickle
from statistics import fmean, stdev

import numpy as np

from .domain import Kind
from .research import (
    compute_technicals,
    fundamental_as_of,
    load_ohlcv_and_fundamentals,
    ohlcv_window,
)


def returns(levels):
    return tuple(b / a - 1 for a, b in zip(levels, levels[1:]))


def _ret(arr: np.ndarray, lag: int) -> float:
    if len(arr) <= lag or arr[-1 - lag] <= 0:
        return 0.0
    return float(arr[-1] / arr[-1 - lag] - 1.0)


def _vol(arr: np.ndarray, window: int) -> float:
    sub = arr[-(window + 1) :]
    if len(sub) < 3:
        return 0.15
    r = sub[1:] / sub[:-1] - 1.0
    return max(0.005, float(np.std(r, ddof=1) * sqrt(252)))


CORE_FEATURE_NAMES = [
    "ret_5d", "ret_21d", "ret_63d", "ret_126d", "ret_252d",
    "vol_21d", "vol_63d", "vol_ratio", "dd_63d", "dd_252d",
    "ma_ratio_21_63", "ma_ratio_63_252", "rel_ret_21d", "rel_ret_63d",
    "idx_ret_21d", "idx_vol_21d",
    "equity_fraction", "is_debt", "duration", "coupon_rate", "risk_scale",
]

TECH_FUND_FEATURE_NAMES = CORE_FEATURE_NAMES + [
    "rsi_14_norm", "macd_hist_pct", "bb_pct_b", "atr_14_pct",
    "sma_50_200", "pos_52w", "rel_volume", "obv_trend_21d",
    "has_fundamentals", "earnings_yield", "book_to_market",
    "roe", "net_margin", "debt_to_equity", "rev_growth", "div_yield", "log_mcap_cr",
    "sharpe_mom_63", "sharpe_mom_126", "low_vol_score", "quality_score", "vol_managed_scale",
]


def _clamp(v: float | None, lo: float, hi: float, default: float = 0.0) -> float:
    if v is None or not np.isfinite(v):
        return default
    return float(max(lo, min(hi, v)))


def extract_features(
    history, index_history, equity_fraction, is_debt, duration, coupon_rate, risk_scale,
    *, tech: dict | None = None, fund: dict | None = None, extended: bool = False,
):
    arr = np.asarray(history, dtype=np.float64)
    idx = np.asarray(index_history if len(index_history) >= 22 else history, dtype=np.float64)
    r5 = _ret(arr, min(5, len(arr) - 1))
    r21 = _ret(arr, min(21, len(arr) - 1))
    r63 = _ret(arr, min(63, len(arr) - 1))
    r126 = _ret(arr, min(126, len(arr) - 1))
    r252 = _ret(arr, min(252, len(arr) - 1))
    v21 = _vol(arr, 21)
    v63 = _vol(arr, 63)
    v_ratio = v21 / max(v63, 0.005)
    p63 = np.max(arr[-min(63, len(arr)) :])
    p252 = np.max(arr[-min(252, len(arr)) :])
    dd63 = float(arr[-1] / p63 - 1.0) if p63 > 0 else 0.0
    dd252 = float(arr[-1] / p252 - 1.0) if p252 > 0 else 0.0
    sma21 = float(np.mean(arr[-min(21, len(arr)) :]))
    sma63 = float(np.mean(arr[-min(63, len(arr)) :]))
    sma252 = float(np.mean(arr[-min(252, len(arr)) :]))
    ma_21_63 = sma21 / sma63 - 1.0 if sma63 > 0 else 0.0
    ma_63_252 = sma63 / sma252 - 1.0 if sma252 > 0 else 0.0
    ir21 = _ret(idx, min(21, len(idx) - 1))
    ir63 = _ret(idx, min(63, len(idx) - 1))
    iv21 = _vol(idx, 21)
    core = [
        r5, r21, r63, r126, r252, v21, v63, v_ratio, dd63, dd252,
        ma_21_63, ma_63_252, r21 - ir21, r63 - ir63, ir21, iv21,
        float(equity_fraction), float(is_debt), float(duration), float(coupon_rate), float(risk_scale),
    ]
    if not extended:
        return core
    t = tech if tech is not None else compute_technicals(arr)
    f = fund if fund is not None else {}
    roe_c = _clamp(f.get("roe"), -1.0, 1.0, 0.12)
    nm_c = _clamp(f.get("net_margin"), -1.0, 1.0, 0.10)
    de_c = _clamp(f.get("debt_to_equity"), 0.0, 10.0, 0.5)
    sharpe_m63 = _clamp((r63 - r5) / max(0.05, v63), -4.0, 4.0, 0.0)
    sharpe_m126 = _clamp((r126 - r21) / max(0.05, v63), -4.0, 4.0, 0.0)
    low_vol = _clamp(0.20 / max(0.08, v63), 0.2, 2.5, 1.0)
    qual_score = _clamp(0.5 * roe_c + 0.5 * nm_c - 0.15 * min(3.0, de_c), -1.0, 1.5, 0.05)
    vol_mgd = _clamp((0.14 / max(0.08, iv21)) ** 0.5, 0.5, 1.35, 1.0)
    return core + [
        _clamp((t["rsi_14"] - 50.0) / 50.0, -1.0, 1.0, 0.0),
        _clamp(t["macd_hist_pct"], -0.1, 0.1, 0.0),
        _clamp(t["bb_pct_b"], -0.5, 1.5, 0.5),
        _clamp(t["atr_14_pct"], 0.0, 0.15, 0.015),
        _clamp(t["sma_50_200"], -0.5, 0.5, 0.0),
        _clamp(t["pos_52w"], 0.0, 1.0, 0.5),
        _clamp(t["rel_volume"], 0.0, 5.0, 1.0),
        _clamp(t["obv_trend_21d"], -1.0, 1.0, 0.0),
        _clamp(f.get("has_fundamentals", 0.0), 0.0, 1.0, 0.0),
        _clamp(f.get("earnings_yield"), -0.5, 0.5, 0.04),
        _clamp(f.get("book_to_market"), -0.5, 3.0, 0.25),
        roe_c,
        nm_c,
        de_c,
        _clamp(f.get("rev_growth"), -0.8, 2.0, 0.08),
        _clamp(f.get("div_yield"), 0.0, 0.15, 0.0),
        _clamp(f.get("log_mcap_cr"), 1.0, 8.0, 4.5),
        sharpe_m63,
        sharpe_m126,
        low_vol,
        qual_score,
        vol_mgd,
    ]


@lru_cache(maxsize=1)
def _trained_model():
    path = Path(__file__).resolve().parents[1] / "models" / "agent2_v1" / "model.pkl"
    if not path.exists():
        return None
    with path.open("rb") as f:
        return pickle.load(f)


@dataclass(frozen=True)
class Release:
    series: str
    value: float
    available: date
    source: str


@dataclass(frozen=True)
class NewsEvent:
    published: date
    source: str
    category: str
    severity: int


@dataclass(frozen=True)
class Macro:
    as_of: date
    regime: str
    risk_scale: float
    evidence: tuple
    fallback: bool
    regime_probs: tuple = ()
    statistical_regime: str = "neutral"


def _statistical_regime_probs(levels, tight: bool, event_sev: int) -> tuple[tuple[str, float], str]:
    """Interpretable volatility + trend statistical alternative to rule thresholds."""
    if len(levels) < 22:
        probs = (("expansion", 0.25), ("neutral", 0.50), ("defensive", 0.25))
        return probs, "neutral"
    arr = np.asarray(levels[-64:], dtype=np.float64)
    rets = arr[1:] / arr[:-1] - 1.0
    vol = float(np.std(rets[-21:], ddof=1) * sqrt(252)) if len(rets) >= 3 else 0.14
    t21 = float(levels[-1] / levels[-21] - 1.0)
    stress_z = max(-3.0, min(3.0, (vol - 0.16) / 0.06 - t21 / 0.04 + (0.8 if tight else 0.0) + 0.5 * event_sev))
    exp_z = max(-3.0, min(3.0, t21 / 0.04 - max(0.0, vol - 0.14) / 0.06 - (0.6 if tight else 0.0)))
    w_stress = exp(stress_z)
    w_exp = exp(exp_z)
    w_neu = 1.5
    tot = w_stress + w_exp + w_exp * 0 + w_neu
    p_def = round(w_stress / tot, 4)
    p_exp = round(w_exp / tot, 4)
    p_neu = round(max(0.0, 1.0 - p_def - p_exp), 4)
    stat_reg = "defensive" if p_def > max(p_neu, p_exp) else ("expansion" if p_exp > p_neu else "neutral")
    return (("expansion", p_exp), ("neutral", p_neu), ("defensive", p_def)), stat_reg


def macro(snap, releases=(), news=()):
    latest = {}
    for r in sorted(releases, key=lambda r:r.available):
        if r.source and r.available <= snap.day and (snap.day-r.available).days <= 180:
            latest[r.series] = r
    events = [e for e in news if getattr(e, "source", "") and isinstance(getattr(e, "severity", None), int)
              and 0 <= (snap.day-e.published).days <= 7
              and e.category in ("downgrade","rate-rise","liquidity") and e.severity in (1,2,3)]
    levels = snap.history.get("INDEX", ())
    trend = levels[-1]/levels[-21]-1 if len(levels) >= 21 else 0
    tight = "policy_rate_change_bps" in latest and latest["policy_rate_change_bps"].value >= 50
    max_sev = max((e.severity for e in events), default=0)
    stressed = trend < -.05 or tight or max_sev == 3
    probs, stat_reg = _statistical_regime_probs(levels, tight, max_sev)
    return Macro(snap.day,"defensive" if stressed else "neutral",.65 if stressed else 1.,
                 tuple(r.source for r in latest.values())+tuple(e.source for e in events),
                 not bool(latest or events), probs, stat_reg)


def compare_regimes(snaps, releases=(), news=()):
    """Compare threshold regime baseline vs statistical Gaussian/vol alternative."""
    agree, fwd_def, fwd_norm = 0, [], []
    for t in range(21, len(snaps) - 21):
        m = macro(snaps[t], releases, news)
        agree += int(m.regime == m.statistical_regime)
        idx = snaps[t + 21].history.get("INDEX", ())
        cur = snaps[t].history.get("INDEX", ())
        if idx and cur:
            r21 = idx[-1] / cur[-1] - 1
            (fwd_def if m.regime == "defensive" else fwd_norm).append(r21)
    n = max(1, len(snaps) - 42)
    return {
        "sessions": len(snaps) - 42,
        "agreement_rate": round(agree / n, 4),
        "defensive_sessions": len(fwd_def),
        "neutral_sessions": len(fwd_norm),
        "mean_fwd_21d_defensive": round(fmean(fwd_def), 5) if fwd_def else None,
        "mean_fwd_21d_neutral": round(fmean(fwd_norm), 5) if fwd_norm else None,
    }


@dataclass(frozen=True)
class Forecast:
    symbol: str
    as_of: date
    annual: float
    volatility: float
    quantiles: dict
    age_days: int
    observations: int
    reason: str
    version: str = "shrinkage-factor-1"


_FORECAST_CACHE: dict = {}


def model_as_of(day):
    model = _trained_model()
    if not model:
        return None
    # Older shipped artifacts declare the first post-calibration date in test_window.
    boundary = model.get("available_from", model.get("test_window", "").split("..")[0])
    try:
        available = date.fromisoformat(boundary)
    except (ValueError, TypeError):
        return None
    return model if day >= available else None


def forecasts(snap, instruments, context):
    model = model_as_of(snap.day)
    ver = model.get("version", "lgbm-xgb-factor-v1") if model else "shrinkage-factor-1"
    extended = bool(model and len(model.get("feature_names", ())) > len(CORE_FEATURE_NAMES))
    ckey = (snap.id, context.risk_scale, ver, tuple(sorted((k, v.coupon_bps, v.equity_fraction) for k, v in instruments.items())))
    if ckey in _FORECAST_CACHE:
        return dict(_FORECAST_CACHE[ckey])
    ohlcv_map, div_map, fund_map = load_ohlcv_and_fundamentals() if extended else ({}, {}, {})
    idx_hist = snap.history.get("INDEX", ())
    eligible = []
    ml_rows, ml_meta = [], []
    for symbol, tick in snap.ticks.items():
        series = returns(snap.history[symbol][-64:])
        inst = instruments[symbol]
        if len(series) < 10 or (inst.maturity and inst.maturity <= snap.day):
            continue
        vol = max(.005, stdev(series) * sqrt(252))
        is_debt = inst.kind in (Kind.BOND, Kind.GSEC, Kind.BILL)
        if model is not None and not is_debt and len(snap.history[symbol]) >= 22:
            tech, fund = None, None
            if extended:
                win = ohlcv_window(symbol, snap.day, ohlcv_map)
                tech = compute_technicals(*win) if win is not None else compute_technicals(snap.history[symbol])
                if inst.kind == Kind.EQUITY and symbol in fund_map:
                    fund = fundamental_as_of(symbol, snap.day, tick.price / 100.0, fund_map, div_map)
            ml_rows.append(extract_features(
                snap.history[symbol], idx_hist, inst.equity_fraction, 0.0,
                inst.duration, inst.coupon_bps / 10000.0, context.risk_scale,
                tech=tech, fund=fund, extended=extended,
            ))
            ml_meta.append((symbol, tick, series, vol, tech, fund))
        else:
            eligible.append((symbol, tick, inst, series, vol, is_debt))

    result = {}
    if ml_rows:
        X = np.asarray(ml_rows, dtype=np.float64)
        w = model["weights"]
        preds_1m = w["lgb"] * model["lgbm"].predict(X) + w["xgb"] * model["xgboost"].predict(X)
        if w.get("alpha", 0.0) > 0 and "lgbm_alpha" in model:
            # Map cross-sectional standardized alpha prediction to incremental 1m return tilt
            alpha_z = np.clip(model["lgbm_alpha"].predict(X), -2.5, 2.5)
            idx_21 = X[:, 14]
            vols_1m = np.maximum(0.02, X[:, 6] * sqrt(1.0 / 12.0))
            preds_1m = preds_1m + w["alpha"] * alpha_z * vols_1m + 0.0 * idx_21
        z = float(model.get("interval_z", 1.645))
        for (symbol, tick, series, vol, tech, fund), p1m in zip(ml_meta, preds_1m):
            p1m_c = max(-0.20, min(0.20, float(p1m)))
            hist_arr = snap.history[symbol]
            r126 = _ret(np.asarray(hist_arr, dtype=np.float64), min(126, len(hist_arr) - 1))
            prior = (.055 if instruments[symbol].equity_fraction == 0 else .085 * context.risk_scale)
            ann_ml = max(-0.25, min(0.35, 6.0 * p1m_c + 0.20 * max(-0.3, min(0.4, r126))))
            annual = max(-0.25, min(0.40, 0.60 * ann_ml + 0.40 * prior))
            intervals = {}
            for months in (1, 3, 6, 12):
                mean = (1 + annual) ** (months / 12) - 1
                width = z * vol * sqrt(months / 12)
                intervals[str(months)] = (max(-1, mean - width), mean, mean + width)
            if tech and fund and fund.get("pe"):
                reason = f"ml tech+fund (RSI {tech['rsi_14']:.0f}, P/E {fund['pe']:.1f}, ROE {(fund.get('roe') or 0)*100:.0f}%)"
            elif tech:
                reason = f"ml technicals ({tech['signal']}, RSI {tech['rsi_14']:.0f})"
            else:
                reason = "ml ensemble (lgbm+xgb) and regime context"
            result[symbol] = Forecast(
                symbol, snap.day, annual, vol, intervals, (snap.day - tick.observed).days,
                len(series), reason, ver,
            )

    for symbol, tick, inst, series, vol, is_debt in eligible:
        if is_debt:
            prior = inst.coupon_bps / 10000 or .055
            if inst.kind == Kind.BOND:
                prior -= .008
            reason = "coupon carry and credit-loss prior"
        else:
            prior = .085 * context.risk_scale
            reason = "regime-adjusted equity prior"
        annual = .85 * prior + .15 * max(-.45, min(.45, fmean(series) * 252))
        intervals = {}
        for months in (1, 3, 6, 12):
            mean = (1 + annual) ** (months / 12) - 1
            width = 1.645 * vol * sqrt(months / 12)
            intervals[str(months)] = (max(-1, mean - width), mean, mean + width)
        result[symbol] = Forecast(symbol, snap.day, annual, vol, intervals, (snap.day - tick.observed).days, len(series), reason)
    if len(_FORECAST_CACHE) > 4096:
        _FORECAST_CACHE.clear()
    _FORECAST_CACHE[ckey] = result
    return dict(result)


def validate_forecasts(snaps, instruments, horizon=21):
    """Forward labels end after prediction. Non-overlapping evaluation origins."""
    errors, naive_errors, hits, ranks = [], [], [], []
    for t in range(63,len(snaps)-horizon,horizon):
        current, future = snaps[t], snaps[t+horizon]
        ranked = []
        for k,f in forecasts(current,instruments,macro(current)).items():
            if k not in future.ticks or future.ticks[k].observed != future.day:
                continue
            realized = future.history[k][-1]/current.history[k][-1]-1
            lo, mean, hi = f.quantiles["1"]
            errors.append(abs(realized-mean))
            hist = current.history[k]
            naive_errors.append(abs(realized-(hist[-1]/hist[-horizon-1]-1)))
            hits.append(lo <= realized <= hi)
            ranked.append((mean,realized))
        if len(ranked)>1:
            predicted = sorted(range(len(ranked)),key=lambda i:ranked[i][0])
            actual = sorted(range(len(ranked)),key=lambda i:ranked[i][1])
            n = len(predicted)
            ranks.append(1-6*sum((i-actual.index(k))**2 for i,k in enumerate(predicted))/(n*(n*n-1)))
    return {"observations":len(errors),"mean_absolute_error":fmean(errors) if errors else None,
            "naive_mae":fmean(naive_errors) if errors else None,"interval_coverage":fmean(hits) if hits else None,
            "rank_correlation":fmean(ranks) if ranks else None}
