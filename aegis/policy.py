"""Internal policy v1. Positive violation magnitudes allow monotonic remediation."""
from collections import defaultdict
from .domain import Kind

DEBT = {Kind.GSEC, Kind.BOND, Kind.BILL}


def violations(state, mandate, snap, instruments):
    prices = snap.prices
    nav = state.value(prices)
    if nav <= 0:
        return {"NAV":1}
    issuer, sector = defaultdict(float), defaultdict(float)
    equity = 0.
    result = {"CASH":mandate.cash_floor - state.cash/nav}
    for sym,q in state.positions.items():
        if not q:
            continue
        inst = instruments[sym]
        weight = q*prices[sym]/nav
        equity += weight * (1 if inst.kind == Kind.EQUITY else inst.equity_fraction)
        for key,w in inst.issuers or ((inst.issuer,1.),):
            issuer[key] += weight*w
        for key,w in inst.sectors or ((inst.sector,1.),):
            sector[key] += weight*w
        if inst.kind not in mandate.allowed:
            result["ASSET:"+sym] = weight
        if inst.kind in DEBT:
            if inst.rating < mandate.min_rating:
                result["CREDIT:"+sym] = weight
            if inst.maturity is None or not snap.day < inst.maturity <= mandate.end:
                result["MATURITY:"+sym] = weight
        if q<0 or q%inst.lot:
            result["UNITS:"+sym] = abs(q)
    result["EQUITY"] = equity-mandate.equity_cap
    for key,w in issuer.items():
        result["ISSUER:"+key] = w-mandate.issuer_cap
    for key,w in sector.items():
        result["SECTOR:"+key] = w-mandate.sector_cap
    return {k:round(v,10) for k,v in result.items() if v > 1e-9}


def reduces(before, after):
    return bool(before) and all(v <= before.get(k,0)+1e-9 for k,v in after.items()) and any(
        after.get(k,0) < v-1e-9 for k,v in before.items())
