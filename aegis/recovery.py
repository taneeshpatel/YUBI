"""Compare a bounded set of one-instrument trades with holding the current portfolio."""
from dataclasses import dataclass
from .domain import fee


@dataclass(frozen=True)
class Decision:
    symbol: str
    quantity: int
    benefit: float
    reason: str


def options(state,m,snap,instruments,allocation,causes,days_since_fill):
    emergency = "horizon" in causes or any(c.startswith("passive/") for c in causes)
    nav = state.value(snap.prices)
    uninvested = not any(state.positions.values())
    deploying = m.feasible and m.start<=snap.day<m.end and nav>0 and state.cash/nav > max(.35, m.cash_floor+.15) and not any(state.settlements.values())
    wait_days = 0 if uninvested else (3 if deploying else 10)
    if state.paused or (not emergency and days_since_fill<wait_days):
        return [Decision("",0,0,"paused or cooling down")]
    spendable = max(0, state.cash - int(nav * m.cash_floor))
    proposals = []
    for k in sorted(set(state.positions) | set(allocation.weights)):
        if not snap.ticks[k].executable or snap.ticks[k].observed!=snap.day:
            continue
        price, lot = snap.prices[k],instruments[k].lot
        held = state.positions.get(k,0)
        desired = int(nav*allocation.weights.get(k,0)/price/lot)*lot
        q = desired-held
        if q > 0 and not emergency:
            affordable = int(spendable // max(1, int(price * 1.003)) // lot) * lot
            q = min(q, affordable)
        if not q:
            continue
        excess = abs(q*price)/nav
        cost = fee(q*price)/nav
        if emergency and q>0:
            continue
        benefit = excess*.04-cost
        min_band = .025 if held == 0 else .12
        if not emergency and (excess < min_band or benefit <= .0003):
            continue
        proposals.append(Decision(k,q,benefit,"urgent remediation" if emergency else "reduce allocation drift after costs"))
    proposals.sort(key=lambda d:(emergency and d.quantity<0,d.benefit),reverse=True)
    return proposals+[Decision("",0,0,"hold within bands or no eligible improvement")]
