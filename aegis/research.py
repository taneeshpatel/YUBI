"""Point-in-time Technical & Fundamental Research Engine for Agent 2 and Portal UI."""
from __future__ import annotations

import json
import math
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import numpy as np

from .domain import Kind

STATUTORY_FILING_LAG_DAYS = 45  # Conservative SEBI Reg 33 filing publication lag


def _ema(arr: np.ndarray, span: int) -> np.ndarray:
    alpha = 2.0 / (span + 1.0)
    out = np.empty_like(arr, dtype=np.float64)
    out[0] = arr[0]
    for i in range(1, len(arr)):
        out[i] = alpha * arr[i] + (1.0 - alpha) * out[i - 1]
    return out


def compute_technicals(close, high=None, low=None, volume=None) -> dict:
    """Compute causal point-in-time technical indicators from trailing price/OHLCV history."""
    c = np.asarray(close, dtype=np.float64)
    n = len(c)
    if n < 5 or c[-1] <= 0:
        return {
            "rsi_14": 50.0,
            "macd_hist_pct": 0.0,
            "bb_pct_b": 0.5,
            "atr_14_pct": 0.015,
            "sma_50_200": 0.0,
            "pos_52w": 0.5,
            "rel_volume": 1.0,
            "obv_trend_21d": 0.0,
            "signal": "Neutral",
        }
    h = np.asarray(high if high is not None and len(high) == n else c, dtype=np.float64)
    l = np.asarray(low if low is not None and len(low) == n else c, dtype=np.float64)
    v = np.asarray(volume if volume is not None and len(volume) == n else np.zeros(n), dtype=np.float64)

    # 1. RSI (14)
    diff = np.diff(c[-min(n, 64):])
    gains = np.where(diff > 0, diff, 0.0)
    losses = np.where(diff < 0, -diff, 0.0)
    w = min(14, len(gains))
    avg_g = float(np.mean(gains[-w:])) if w > 0 else 0.0
    avg_l = float(np.mean(losses[-w:])) if w > 0 else 0.0
    rsi = 100.0 if avg_l < 1e-12 and avg_g > 0 else (50.0 if avg_l < 1e-12 else 100.0 - 100.0 / (1.0 + avg_g / avg_l))

    # 2. MACD (12, 26, 9) histogram % of price
    tail = c[-min(n, 90):]
    ema12 = _ema(tail, 12)
    ema26 = _ema(tail, 26)
    macd_line = ema12 - ema26
    sig_line = _ema(macd_line, 9)
    macd_hist_pct = float((macd_line[-1] - sig_line[-1]) / c[-1])

    # 3. Bollinger Bands (20, 2 std) %B
    w20 = c[-min(n, 20):]
    m20 = float(np.mean(w20))
    s20 = float(np.std(w20)) if len(w20) > 2 else 0.0
    if s20 > 1e-9:
        bb_b = float((c[-1] - (m20 - 2.0 * s20)) / (4.0 * s20))
    else:
        bb_b = 0.5

    # 4. ATR (14) % of price
    k_atr = min(14, n - 1)
    tr = np.maximum(
        h[-k_atr:] - l[-k_atr:],
        np.maximum(np.abs(h[-k_atr:] - c[-k_atr - 1 : -1]), np.abs(l[-k_atr:] - c[-k_atr - 1 : -1])),
    )
    atr_pct = float(np.mean(tr) / c[-1]) if len(tr) else 0.015

    # 5. SMA 50 / SMA 200 golden-cross ratio & 52W range position
    sma50 = float(np.mean(c[-min(n, 50):]))
    sma200 = float(np.mean(c[-min(n, 200):]))
    sma_50_200 = (sma50 / sma200 - 1.0) if sma200 > 0 else 0.0
    h52 = float(np.max(h[-min(n, 252):]))
    l52 = float(np.min(l[-min(n, 252):]))
    pos_52w = float((c[-1] - l52) / (h52 - l52)) if h52 > l52 + 1e-9 else 0.5

    # 6. Relative Volume (5d / 20d) & OBV normalized slope (21d)
    if np.sum(v[-min(n, 20):]) > 0:
        v5 = float(np.mean(v[-min(n, 5):]))
        v20 = float(np.mean(v[-min(n, 20):]))
        rel_vol = v5 / max(v20, 1.0)
        k_obv = min(21, n - 1)
        signed_v = np.sign(np.diff(c[-(k_obv + 1):])) * v[-k_obv:]
        obv_trend = float(np.sum(signed_v) / max(1.0, np.sum(v[-k_obv:])))
    else:
        rel_vol = 1.0
        obv_trend = 0.0

    # Technical synthesis label
    if rsi >= 72:
        sig = "Overbought"
    elif rsi <= 32 and macd_hist_pct > -0.005:
        sig = "Oversold Bounce"
    elif sma_50_200 > 0.02 and macd_hist_pct > 0 and rsi >= 48:
        sig = "Strong Uptrend"
    elif sma_50_200 > 0 or macd_hist_pct > 0.002:
        sig = "Accumulate"
    elif sma_50_200 < -0.03 and macd_hist_pct < 0:
        sig = "Downtrend"
    else:
        sig = "Neutral"

    return {
        "rsi_14": round(rsi, 2),
        "macd_hist_pct": round(macd_hist_pct, 5),
        "bb_pct_b": round(max(-0.5, min(1.5, bb_b)), 4),
        "atr_14_pct": round(atr_pct, 5),
        "sma_50_200": round(sma_50_200, 5),
        "pos_52w": round(max(0.0, min(1.0, pos_52w)), 4),
        "rel_volume": round(min(5.0, rel_vol), 3),
        "obv_trend_21d": round(max(-1.0, min(1.0, obv_trend)), 4),
        "signal": sig,
    }


@lru_cache(maxsize=2)
def load_ohlcv_and_fundamentals(root_str: str = "data/private") -> tuple[dict, dict, dict]:
    """Load real historical OHLCV arrays, dividend events, and dated fundamental statements."""
    from .real_data import EQUITY_SPECS, ETF_SPECS

    root = Path(root_str)
    if not (root / "normalized").exists():
        return {}, {}, {}

    yahoo_to_sym = {ys: sym for sym, ys, *_ in list(EQUITY_SPECS) + list(ETF_SPECS)}
    ohlcv: dict[str, tuple[list[date], dict[date, int], np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}
    dividends: dict[str, list[tuple[date, float]]] = {}
    fundamentals: dict[str, dict[str, list[tuple[date, float]]]] = {}

    # Prefer actions/*.raw (which include div & split events) or normalized/*.raw Yahoo charts
    best_charts: dict[str, tuple[int, bool, dict]] = {}
    for folder, has_events in (("actions", True), ("normalized", False)):
        p = root / folder
        if not p.exists():
            continue
        for mf in p.glob("*.json"):
            try:
                meta = json.loads(mf.read_text(encoding="utf-8"))
                origin = meta.get("origin", "")
                if "query1.finance.yahoo.com/v8/finance/chart" in origin:
                    raw = json.loads(mf.with_suffix(".raw").read_text(encoding="utf-8"))
                    res = (raw.get("chart") or {}).get("result") or []
                    if not res:
                        continue
                    ys = res[0]["meta"]["symbol"]
                    ts = res[0].get("timestamp") or []
                    prev = best_charts.get(ys)
                    if prev is None or (has_events and not prev[1]) or len(ts) > prev[0]:
                        best_charts[ys] = (len(ts), has_events, res[0])
                elif "fundamentals-timeseries" in origin:
                    raw = json.loads(mf.with_suffix(".raw").read_text(encoding="utf-8"))
                    res_list = (raw.get("timeseries") or {}).get("result") or []
                    if not res_list:
                        continue
                    ys = res_list[0]["meta"]["symbol"][0]
                    fmap = fundamentals.setdefault(ys, {})
                    for block in res_list:
                        mtype = block["meta"]["type"][0]
                        items = []
                        for row in block.get(mtype) or []:
                            try:
                                as_of = date.fromisoformat(row["asOfDate"])
                                avail = as_of + timedelta(days=STATUTORY_FILING_LAG_DAYS)
                                val = float(row["reportedValue"]["raw"])
                                items.append((avail, val))
                            except Exception:
                                continue
                        if items:
                            items.sort(key=lambda x: x[0])
                            fmap[mtype] = items
                            key_alias = yahoo_to_sym.get(ys)
                            if key_alias:
                                fundamentals.setdefault(key_alias, {})[mtype] = items
            except Exception:
                continue

    for ys, (_, _, res) in best_charts.items():
        ts = res.get("timestamp") or []
        q = (res.get("indicators", {}).get("quote") or [{}])[0]
        cl, hi, lo, vol = q.get("close") or [], q.get("high") or [], q.get("low") or [], q.get("volume") or []
        adj = ((res.get("indicators", {}).get("adjclose") or [{}])[0]).get("adjclose") or cl
        days_list, c_arr, h_arr, l_arr, v_arr = [], [], [], [], []
        for t, c, a, hh, ll, vv in zip(ts, cl, adj, hi, lo, vol):
            pv = a if (a is not None and a > 0) else c
            if pv is None or pv <= 0:
                continue
            ratio = (pv / c) if (c and c > 0) else 1.0
            d = datetime.fromtimestamp(t, timezone.utc).date()
            days_list.append(d)
            c_arr.append(float(pv))
            h_arr.append(float(hh) * ratio if hh and hh > 0 else float(pv))
            l_arr.append(float(ll) * ratio if ll and ll > 0 else float(pv))
            v_arr.append(float(vv) if vv and vv > 0 else 0.0)
        if days_list:
            lookup = {d: i for i, d in enumerate(days_list)}
            pack = (
                days_list,
                lookup,
                np.asarray(c_arr, dtype=np.float64),
                np.asarray(h_arr, dtype=np.float64),
                np.asarray(l_arr, dtype=np.float64),
                np.asarray(v_arr, dtype=np.float64),
            )
            ohlcv[ys] = pack
            if ys in yahoo_to_sym:
                ohlcv[yahoo_to_sym[ys]] = pack
        evs = (res.get("events") or {}).get("dividends") or {}
        if evs:
            divs = []
            for k, dv in evs.items():
                try:
                    d = datetime.fromtimestamp(int(dv["date"]), timezone.utc).date()
                    divs.append((d, float(dv["amount"])))
                except Exception:
                    continue
            divs.sort()
            dividends[ys] = divs
            if ys in yahoo_to_sym:
                dividends[yahoo_to_sym[ys]] = divs

    return ohlcv, dividends, fundamentals


def _latest_before(series: list[tuple[date, float]] | None, as_of: date) -> float | None:
    if not series:
        return None
    dates = [x[0] for x in series]
    idx = bisect_right(dates, as_of) - 1
    return series[idx][1] if idx >= 0 else None


def _ttm_or_annual(fmap: dict, ann_key: str, q_key: str, as_of: date) -> tuple[float | None, float | None]:
    """Return latest point-in-time (value, prior_year_value) respecting filing lag."""
    q_list = [x for x in fmap.get(q_key, ()) if x[0] <= as_of]
    a_list = [x for x in fmap.get(ann_key, ()) if x[0] <= as_of]
    cur = None
    prev = None
    if len(q_list) >= 4:
        cur = sum(x[1] for x in q_list[-4:])
    elif a_list:
        cur = a_list[-1][1]
    if len(a_list) >= 2:
        prev = a_list[-2][1]
        if cur is None:
            cur = a_list[-1][1]
    return cur, prev


def fundamental_as_of(symbol: str, as_of: date, price_inr: float, fundamentals: dict, dividends: dict) -> dict:
    """Compute point-in-time valuation, quality, leverage, and yield ratios as of `as_of`."""
    fmap = fundamentals.get(symbol, {})
    rev, rev_prev = _ttm_or_annual(fmap, "annualTotalRevenue", "quarterlyTotalRevenue", as_of)
    op_inc, _ = _ttm_or_annual(fmap, "annualOperatingIncome", "quarterlyOperatingIncome", as_of)
    net_inc, _ = _ttm_or_annual(fmap, "annualNetIncome", "quarterlyNetIncome", as_of)
    eq = _latest_before(fmap.get("quarterlyStockholdersEquity"), as_of) or _latest_before(fmap.get("annualStockholdersEquity"), as_of)
    debt = _latest_before(fmap.get("quarterlyTotalDebt"), as_of) or _latest_before(fmap.get("annualTotalDebt"), as_of)
    shares = _latest_before(fmap.get("quarterlyOrdinarySharesNumber"), as_of) or _latest_before(fmap.get("annualOrdinarySharesNumber"), as_of)
    fcf = _latest_before(fmap.get("annualFreeCashFlow"), as_of)

    mcap = price_inr * shares if (shares and price_inr > 0) else None
    roe = (net_inc / eq) if (net_inc is not None and eq and eq > 0) else None
    net_margin = (net_inc / rev) if (net_inc is not None and rev and rev > 0) else None
    op_margin = (op_inc / rev) if (op_inc is not None and rev and rev > 0) else None
    d_to_e = (debt / eq) if (debt is not None and eq and eq > 0) else None
    rev_growth = (rev / rev_prev - 1.0) if (rev is not None and rev_prev and rev_prev > 0) else None
    earn_yield = (net_inc / mcap) if (net_inc is not None and mcap and mcap > 0) else None
    book_mkt = (eq / mcap) if (eq is not None and mcap and mcap > 0) else None
    fcf_yield = (fcf / mcap) if (fcf is not None and mcap and mcap > 0) else None
    pe = (1.0 / earn_yield) if (earn_yield and earn_yield > 0.001) else None
    pb = (1.0 / book_mkt) if (book_mkt and book_mkt > 0.001) else None

    divs = dividends.get(symbol, ())
    cutoff = as_of - timedelta(days=365)
    div_12m = sum(val for d, val in divs if cutoff < d <= as_of) if divs else 0.0
    div_yield = (div_12m / price_inr) if (price_inr > 0 and div_12m > 0) else 0.0

    rating = "No Filing Data"
    if roe is not None or pe is not None:
        if (roe or 0) >= 0.16 and (pe or 99) <= 28 and (d_to_e or 0) <= 1.0:
            rating = "High Quality Value"
        elif (roe or 0) >= 0.14 and (net_margin or 0) >= 0.10:
            rating = "Quality Growth"
        elif (d_to_e or 0) > 2.0:
            rating = "High Leverage"
        elif (pe or 0) > 45:
            rating = "Rich Valuation"
        else:
            rating = "Fair Value"

    return {
        "has_fundamentals": 1.0 if (roe is not None or earn_yield is not None) else 0.0,
        "pe": round(pe, 2) if pe is not None else None,
        "pb": round(pb, 2) if pb is not None else None,
        "roe": round(roe, 4) if roe is not None else None,
        "net_margin": round(net_margin, 4) if net_margin is not None else None,
        "op_margin": round(op_margin, 4) if op_margin is not None else None,
        "debt_to_equity": round(d_to_e, 3) if d_to_e is not None else None,
        "rev_growth": round(rev_growth, 4) if rev_growth is not None else None,
        "fcf_yield": round(fcf_yield, 4) if fcf_yield is not None else None,
        "div_yield": round(div_yield, 4),
        "earnings_yield": round(earn_yield, 5) if earn_yield is not None else 0.04,
        "book_to_market": round(book_mkt, 5) if book_mkt is not None else 0.25,
        "log_mcap_cr": round(math.log10(max(1.0, mcap / 1e7)), 3) if mcap else 4.5,
        "rating": rating,
    }


def ohlcv_window(symbol: str, as_of: date, ohlcv_map: dict, window: int = 260):
    """Return trailing point-in-time (close, high, low, volume) arrays up to as_of."""
    pack = ohlcv_map.get(symbol)
    if not pack:
        return None
    days_list, lookup, c, h, l, v = pack
    idx = lookup.get(as_of)
    if idx is None:
        idx = bisect_right(days_list, as_of) - 1
    if idx < 10:
        return None
    s = max(0, idx - window + 1)
    return c[s : idx + 1], h[s : idx + 1], l[s : idx + 1], v[s : idx + 1]


def investigate_universe(snap, instruments, forecasts, context, meta_map=None, root: Path = Path("data/private")) -> list[dict]:
    """Generate structured Agent 2 Technical + Fundamental investigation cards for all universe assets."""
    ohlcv_map, div_map, fund_map = load_ohlcv_and_fundamentals(str(root))
    meta_map = meta_map or {}
    dossiers = []
    for sym, inst in sorted(instruments.items()):
        tick = snap.ticks.get(sym)
        if not tick:
            continue
        px_inr = tick.price / 100.0
        win = ohlcv_window(sym, snap.day, ohlcv_map)
        if win is not None:
            tech = compute_technicals(*win)
        else:
            tech = compute_technicals(snap.history.get(sym, ()))
        if inst.kind == Kind.EQUITY:
            fund = fundamental_as_of(sym, snap.day, px_inr, fund_map, div_map)
        elif inst.kind in (Kind.GSEC, Kind.BOND, Kind.BILL):
            fund = {
                "has_fundamentals": 1.0,
                "pe": None,
                "pb": None,
                "roe": None,
                "net_margin": None,
                "op_margin": None,
                "debt_to_equity": None,
                "rev_growth": None,
                "fcf_yield": None,
                "div_yield": round(inst.coupon_bps / 10000.0, 4),
                "earnings_yield": round(inst.coupon_bps / 10000.0, 5),
                "book_to_market": 1.0,
                "log_mcap_cr": 5.0,
                "rating": f"Credit Rating {['Unrated','A','AA/AA+','SOV/AAA'][min(3, inst.rating)]} · Dur {inst.duration:.1f}y",
            }
        else:
            fund = {
                "has_fundamentals": 1.0,
                "pe": None,
                "pb": None,
                "roe": None,
                "net_margin": None,
                "op_margin": None,
                "debt_to_equity": None,
                "rev_growth": None,
                "fcf_yield": None,
                "div_yield": round(inst.coupon_bps / 10000.0, 4),
                "earnings_yield": round(0.08 * inst.equity_fraction + 0.065 * (1 - inst.equity_fraction), 5),
                "book_to_market": 0.5,
                "log_mcap_cr": 4.8,
                "rating": f"{inst.kind.value.upper()} · Equity {inst.equity_fraction:.0%}",
            }
        fc = forecasts.get(sym)
        ann = fc.annual if fc else 0.0
        vol = fc.volatility if fc else 0.15
        verdict = "High Conviction" if (ann >= 0.11 and tech["signal"] in ("Strong Uptrend", "Accumulate", "Oversold Bounce")) else (
            "Core Hold / Accumulate" if ann >= 0.06 else ("Watchlist / Cautious" if tech["signal"] in ("Overbought", "Downtrend") else "Defensive / Income")
        )
        m_info = meta_map.get(sym, {})
        dossiers.append({
            "symbol": sym,
            "name": m_info.get("name", sym),
            "kind": inst.kind.value,
            "sector": m_info.get("sector", inst.sector),
            "price": tick.price,
            "executable": tick.executable,
            "forecast_annual": round(ann, 4),
            "volatility": round(vol, 4),
            "verdict": verdict,
            "technicals": tech,
            "fundamentals": fund,
        })
    return dossiers
