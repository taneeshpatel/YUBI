"""Daily hard-rule surveillance and monthly benchmark-relative persistence."""
from .policy import violations


def persistence(monthly_excess):
    streak = 0
    for value in reversed(monthly_excess):
        if value >= -.002:
            break
        streak += 1
    if streak >= 6:
        return "investigate"
    if streak >= 3:
        return "warn"
    return "observe" if streak else None


def monitor(ledger, state, m, snap, instruments, relative=()):
    causes = {"passive/"+k for k in violations(state,m,snap,instruments)}
    for k,q in state.positions.items():
        if q and snap.ticks[k].observed!=snap.day:
            causes.add("stale/"+k)
    if snap.day >= m.end and any(state.positions.values()):
        causes.add("horizon")
    if level := persistence(relative):
        causes.add("performance/"+level)
    existing = {row[0] for row in ledger.db.execute(
        "SELECT cause FROM alerts WHERE account=? AND closed IS NULL",(m.account,))}
    day = snap.day.isoformat()
    for c in causes-existing:
        ledger.db.execute("INSERT INTO alerts VALUES(?,?,?,?,NULL)",(m.account,c,day,day))
    for c in causes & existing:
        ledger.db.execute("UPDATE alerts SET last_seen=? WHERE account=? AND cause=? AND closed IS NULL",(day,m.account,c))
    for c in existing-causes:
        ledger.db.execute("UPDATE alerts SET closed=? WHERE account=? AND cause=? AND closed IS NULL",(day,m.account,c))
    return sorted(causes)


def time_weighted(values_and_flows, opening):
    growth = 1.
    previous = opening
    for closing, net_end_flow in values_and_flows:
        if previous <= 0:
            raise ValueError("positive opening value required")
        growth *= (closing-net_end_flow)/previous
        previous = closing
    return growth-1
