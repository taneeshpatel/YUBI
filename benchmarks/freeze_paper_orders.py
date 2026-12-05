"""Save a dated, exclusive-create paper decision file before the next market session."""
import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path

from aegis.domain import canonical
from aegis.intelligence import forecasts, macro
from aegis.ledger import Ledger
from aegis.mandates import compile_mandate, profiles
from aegis.real_data import real_market
from aegis.workflow import step


def main():
    market,releases,news,meta=real_market()
    snap=next(s for s in reversed(list(market.stream())) if s.ticks["INDEX"].executable)
    now=datetime.now(timezone.utc)
    if snap.day>now.date():
        raise ValueError("market data extends beyond decision time")
    ctx=macro(snap,releases,news)
    estimates=forecasts(snap,market.instruments,ctx)
    batches={}
    for strategy in ("full","periodic"):
        ledger=Ledger()
        try:
            batch=[]
            for m in profiles():
                mandate=compile_mandate(m.account,m.capital,m.target,m.tolerance,m.horizon,snap.day,
                    liquidity=m.cash_floor,capacity=m.loss_capacity,allowed=m.allowed,confirmed=True)
                ledger.open(mandate)
                trace=step(ledger,mandate,snap,market.instruments,ctx,estimates,1,True,strategy=strategy)
                proposal=ledger.db.execute("SELECT proposal FROM approvals WHERE account=?",(m.account,)).fetchone()
                order=json.loads(proposal[0]) if proposal else None
                batch.append(dict(mandate=mandate,decision=trace,order=order,
                                  decision_price_paise=snap.prices[order["symbol"]] if order else None))
            batches[strategy]=batch
        finally:
            ledger.close()
    root=Path("runs/execution_and_value")
    root.mkdir(exist_ok=True,parents=True)
    path=root/f"forward_{snap.day}.json"
    if path.exists():
        raise SystemExit("Forward batch already exists: "+str(path))
    files=list(Path("aegis").glob("*.py"))+[Path("models/agent2_v1/model.pkl")]
    batch=dict(recorded_utc=now.isoformat(),market_date=snap.day,market_hash=snap.id,
               source=meta["source"],hashes={str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in files},
               scoring="Observe first subsequent executable close after recording. Check bid/ask and "
               "available quantity at execution, include fees, record missing quotes and rejections. "
               "Compare matched mandates under the same costs. No trade has been sent.",strategies=batches)
    with path.open("x",encoding="utf8") as f:
        f.write(canonical(batch))
    print(path,{k:sum(r["order"] is not None for r in v) for k,v in batches.items()})


if __name__=="__main__":
    main()
