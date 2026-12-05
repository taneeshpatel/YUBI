"""Only persisted authorizations can execute. All actual fills are re-priced and checked under lock."""
import json
from copy import deepcopy
from datetime import date, timedelta

from .domain import Proposal, canonical, digest, fee
from .policy import reduces, violations
from .risk import assess


class Rejected(ValueError):
    pass


def decode(raw):
    d = json.loads(raw)
    for k in ("decided","expires"):
        d[k] = date.fromisoformat(d[k])
    return Proposal(**d)


def check(state,m,snap,instruments,k,q):
    if k not in instruments or not q or type(q) is not int or q % instruments[k].lot:
        raise Rejected("INSTRUMENT_OR_LOT")
    if state.paused or snap.day < m.start or (q>0 and (not m.feasible or snap.day>=m.end)):
        raise Rejected("MANDATE")
    needed = {s for s,v in state.positions.items() if v} | {k}
    if any(s not in snap.ticks or snap.ticks[s].observed != snap.day for s in needed) or not snap.ticks[k].executable:
        raise Rejected("STALE_OR_INDICATIVE")
    if state.positions.get(k,0)+q < 0:
        raise Rejected("SHORT")
    price = snap.ticks[k].price
    if price <= 0:
        raise Rejected("INVALID_PRICE")
    value, cost = q*price,fee(q*price)
    projected = deepcopy(state)
    projected.positions[k] = projected.positions.get(k,0)+q
    if q>0:
        projected.cash -= value+cost
    else:
        projected.settlements["pending"] = -value-cost
    if projected.cash < 0:
        raise Rejected("CASH")
    before = violations(state,m,snap,instruments)
    after = violations(projected,m,snap,instruments)
    if after and not (q<0 and reduces(before,after)):
        raise Rejected(",".join(sorted(after)))
    try:
        risk = assess(projected,m,snap,instruments)
    except (ArithmeticError, KeyError, ValueError) as exc:
        raise Rejected("RISK_UNAVAILABLE") from exc
    if max(risk.scenarios.values()) > m.loss_capacity:
        if q>0 or max(assess(state,m,snap,instruments).scenarios.values()) <= max(risk.scenarios.values()):
            raise Rejected("STRESS_CAPACITY")
    return risk,before,after


class Gateway:
    def __init__(self, ledger, instruments):
        self.ledger, self.instruments = ledger,instruments

    def authorize(self,account,snap,symbol,quantity,event):
        l = self.ledger
        with l.transaction():
            state,m = l.get(account)
            risk,_,_ = check(state,m,snap,self.instruments,symbol,quantity)
            p = Proposal(account,state.version,m.version,symbol,quantity,snap.day,snap.day+timedelta(days=7),
                         snap.id,digest(risk),event)
            row = l.db.execute("SELECT id FROM approvals WHERE account=? AND status='pending'",(account,)).fetchone()
            if row and row[0]!=p.id:
                raise Rejected("ORDER_RESERVED")
            l.db.execute("INSERT OR IGNORE INTO approvals VALUES(?,?,?,?,?)",
                         (p.id,account,canonical(p),canonical(risk),"pending"))
        return p

    def execute(self,account,order_id,snap):
        l = self.ledger
        with l.transaction():
            row = l.db.execute("SELECT * FROM approvals WHERE id=? AND account=?",(order_id,account)).fetchone()
            if not row:
                raise Rejected("UNKNOWN_APPROVAL")
            p = decode(row["proposal"])
            if p.id!=order_id or digest(json.loads(row["risk"])) != p.risk_hash or p.account!=account:
                raise Rejected("EVIDENCE")
            if row["status"]=="filled":
                return "duplicate"
            if row["status"]!="pending":
                return row["status"]
            if snap.day<=p.decided:
                raise Rejected("NEXT_SESSION_REQUIRED")
            state,m = l.get(account)
            status = "filled"
            try:
                if state.version!=p.version or m.version!=p.policy or snap.day>p.expires:
                    raise Rejected("STALE_APPROVAL")
                risk,before,after = check(state,m,snap,self.instruments,p.symbol,p.quantity)
                l._fill(state,p,snap.day,snap.prices[p.symbol],dict(market=snap.id,policy=m.version,
                        risk=digest(risk),post_risk=risk,prior_violations=before,post_violations=after,
                        prices=snap.prices,mandate=m,pre_state=state_to_dict(state)))
            except Rejected as exc:
                status = "rejected:"+str(exc)
            l.db.execute("UPDATE approvals SET status=? WHERE id=?",(status,order_id))
            return status


def state_to_dict(state):
    from dataclasses import asdict
    return asdict(state)
