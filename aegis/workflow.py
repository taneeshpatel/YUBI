"""A bounded account-day workflow. The snapshot is its durable completion marker."""
import json
from dataclasses import asdict
from datetime import date
from .allocation import allocate
from .gateway import Gateway,Rejected
from .recovery import options
from .surveillance import monitor


def step(ledger,m,snap,instruments,ctx,forecasts,benchmark,review,relative=(),flow=0,strategy="full"):
    account = m.account
    day = snap.day.isoformat()
    gateway = Gateway(ledger,instruments)
    with ledger.transaction():
        if ledger.db.execute("SELECT 1 FROM snapshots WHERE account=? AND day=?",(account,day)).fetchone():
            return "duplicate"
        pending = ledger.db.execute("SELECT id FROM approvals WHERE account=? AND status='pending'",(account,)).fetchone()
        ledger.lifecycle(account,snap,instruments)
        fill = gateway.execute(account,pending[0],snap) if pending else None
        if flow:
            ledger.flow(account,"scheduled-"+day,snap.day,flow)
        state,m = ledger.get(account)
        nav = state.value(snap.prices)
        causes = monitor(ledger,state,m,snap,instruments,relative)
        emergency = any(c.startswith("passive/") or c=="horizon" for c in causes)
        deploy_cash = m.feasible and m.start<=snap.day<m.end and nav>0 and state.cash/nav > m.cash_floor+.12
        trace = {"market":snap.id,"regime":ctx.regime,"fill":fill,"alerts":causes,"policy":m.version,"strategy":strategy}
        if (review or emergency or deploy_cash) and not state.paused:
            current = {k:q*snap.prices[k]/nav for k,q in state.positions.items() if q}
            allocation = allocate(m,snap,instruments,forecasts,ctx,current,strategy)
            last = ledger.db.execute("SELECT MAX(day) FROM events WHERE account=? AND kind='fill'",(account,)).fetchone()[0]
            age = (snap.day-date.fromisoformat(last)).days if last else 999
            candidates = options(state,m,snap,instruments,allocation,causes,age)
            trace.update(target=allocation.weights,shortfall=allocation.shortfall,allocation_reason=allocation.reason,
                         attempts=[],decision="hold",reason=candidates[-1].reason)
            invested = sum(q>0 for q in state.positions.values())
            for candidate in candidates[:3]:
                if not candidate.quantity or (strategy=="buy-hold" and invested>=3 and not emergency):
                    break
                try:
                    p = gateway.authorize(account,snap,candidate.symbol,candidate.quantity,
                                          f"{account}/{day}/{candidate.symbol}")
                except (Rejected,TimeoutError) as exc:
                    trace["attempts"].append({"symbol":candidate.symbol,"reason":str(exc)})
                    continue
                trace.update(decision="authorized",proposal=p.id,reason=candidate.reason)
                break
        if review or causes or fill or "decision" in trace:
            ledger.db.execute("INSERT INTO traces VALUES(?,?,?)",(account,day,json.dumps(trace,sort_keys=True)))
        ledger.db.execute("INSERT INTO snapshots VALUES(?,?,?,?,?)",(account,day,nav,state.cash,benchmark))
        return trace
