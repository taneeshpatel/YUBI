"""Constrained long-only mean/variance grid optimizer with a cash residual."""
from collections import defaultdict
from dataclasses import dataclass
from math import sqrt

from .domain import Kind
from .policy import DEBT


@dataclass(frozen=True)
class Allocation:
    weights: dict
    cash: float
    expected: float
    shortfall: float
    reason: str


def allocate(m, snap, instruments, forecasts, context, current=None, strategy="full"):
    if not m.feasible or snap.day >= m.end:
        return Allocation({},1.,0.,m.target,"liquidate at horizon" if snap.day>=m.end else m.reason)
    current = current or {}
    candidates = {}
    for k,f in forecasts.items():
        i = instruments[k]
        if f.age_days or not snap.ticks[k].executable or i.kind not in m.allowed:
            continue
        if i.kind in DEBT and (i.rating < m.min_rating or i.maturity is None or not snap.day < i.maturity <= m.end):
            continue
        candidates[k] = i
    weights = defaultdict(float)
    issuers, sectors = defaultdict(float), defaultdict(float)
    remaining = 1-m.cash_floor-.003
    eq = 0.
    cap = m.equity_cap * context.risk_scale * min(1,(m.end-snap.day).days/180)
    while remaining >= .01-1e-9:
        best, utility = None, 0.
        for k,i in candidates.items():
            e = 1. if i.kind == Kind.EQUITY else i.equity_fraction
            if eq+.01*e > cap + 1e-9:
                continue
            icap = min(m.issuer_cap, .18) if (i.kind == Kind.EQUITY and len(candidates) > 8) else m.issuer_cap
            if any(issuers[x]+.01*w > icap-.002 for x,w in i.issuers or ((i.issuer,1.),)):
                continue
            if any(sectors[x]+.01*w > m.sector_cap-.002 for x,w in i.sectors or ((i.sector,1.),)):
                continue
            f = forecasts[k]
            if strategy == "hrp":
                score = (.04 + max(0.0, f.annual) * 0.25) / max(0.002, f.volatility ** 2) - 4.0 * weights[k]
            elif strategy == "mv":
                score = f.annual - (.6 / m.loss_capacity) * weights[k] * f.volatility ** 2 - .08 * f.volatility
            elif strategy in ("periodic","buy-hold"):
                score = 1 - weights[k]
            elif strategy == "momentum":
                hist = snap.history[k]
                score = 1+hist[-1]/hist[-min(21,len(hist))]-weights[k]
            else:
                score = f.annual - (.6/m.loss_capacity)*weights[k]*f.volatility**2 - .08*f.volatility
                if weights[k] < current.get(k,0):
                    score += .018
            if score > utility:
                best,utility = k,score
        if best is None:
            break
        i = candidates[best]
        weights[best] += .01
        eq += .01*(1 if i.kind == Kind.EQUITY else i.equity_fraction)
        for x,w in i.issuers or ((i.issuer,1.),):
            issuers[x] += .01*w
        for x,w in i.sectors or ((i.sector,1.),):
            sectors[x] += .01*w
        remaining -= .01
    result = {k:round(w,4) for k,w in weights.items() if w}
    expected = sum(w*forecasts[k].annual for k,w in result.items())
    return Allocation(result,round(1-sum(result.values()),4),expected,max(0,m.target-expected),f"feasible grid allocation ({strategy})")


def compare_strategies(m, snap, instruments, forecasts, context, strategies=("full", "mv", "hrp", "momentum", "periodic")):
    """Compare allocation methods under identical mandate and point-in-time market state."""
    out = {}
    for strat in strategies:
        al = allocate(m, snap, instruments, forecasts, context, strategy=strat)
        vol = sqrt(sum((w * forecasts[k].volatility) ** 2 for k, w in al.weights.items()))
        out[strat] = {
            "expected": round(al.expected, 5),
            "approx_vol": round(vol, 5),
            "cash": round(al.cash, 4),
            "holdings": len(al.weights),
            "shortfall": round(al.shortfall, 5),
        }
    return out
