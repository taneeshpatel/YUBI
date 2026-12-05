"""SQLite serializes writer transactions. Each event updates state, journal and outbox together."""
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta

from .domain import canonical, digest, fee
from .mandates import Mandate


@dataclass
class Portfolio:
    account: str
    cash: int
    version: int = 0
    positions: dict = field(default_factory=dict)
    basis: dict = field(default_factory=dict)
    settlements: dict = field(default_factory=dict)
    paused: bool = False

    def value(self, prices):
        return self.cash + sum(self.settlements.values()) + sum(q * prices[k] for k, q in self.positions.items() if q)


SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY, mandate TEXT NOT NULL, state TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(account TEXT REFERENCES accounts(id), id TEXT, day TEXT NOT NULL,
 kind TEXT NOT NULL, evidence TEXT NOT NULL, PRIMARY KEY(account,id));
CREATE TABLE IF NOT EXISTS journal(account TEXT, event TEXT, line INTEGER, book TEXT, amount INTEGER NOT NULL,
 PRIMARY KEY(account,event,line), FOREIGN KEY(account,event) REFERENCES events(account,id));
CREATE TABLE IF NOT EXISTS outbox(account TEXT, event TEXT, payload TEXT NOT NULL, PRIMARY KEY(account,event));
CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY, account TEXT REFERENCES accounts(id), proposal TEXT NOT NULL,
 risk TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alerts(account TEXT, cause TEXT, opened TEXT, last_seen TEXT, closed TEXT,
 PRIMARY KEY(account,cause,opened));
CREATE TABLE IF NOT EXISTS snapshots(account TEXT, day TEXT, value INTEGER, cash INTEGER, benchmark REAL, PRIMARY KEY(account,day));
CREATE TABLE IF NOT EXISTS traces(account TEXT, day TEXT, data TEXT, PRIMARY KEY(account,day));
"""


def mandate_from_json(raw):
    values = json.loads(raw)
    for key in ("start", "end"):
        values[key] = date.fromisoformat(values[key])
    return Mandate(**values)


class Ledger:
    def __init__(self, path=":memory:"):
        self.db = sqlite3.connect(path, isolation_level=None, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    @contextmanager
    def transaction(self):
        if self.db.in_transaction:
            self.db.execute("SAVEPOINT component")
            try:
                yield
                self.db.execute("RELEASE component")
            except BaseException:
                self.db.execute("ROLLBACK TO component")
                self.db.execute("RELEASE component")
                raise
            return
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def open(self, mandate):
        with self.transaction():
            state = Portfolio(mandate.account, mandate.capital)
            self.db.execute("INSERT INTO accounts VALUES(?,?,?)", (state.account, canonical(mandate), canonical(state)))
            self._record(state, "initial", mandate.start, "deposit", {"amount":mandate.capital},
                         [("cash", mandate.capital), ("capital", -mandate.capital)])

    def get(self, account):
        row = self.db.execute("SELECT state,mandate FROM accounts WHERE id=?", (account,)).fetchone()
        if row is None:
            raise KeyError(account)
        return Portfolio(**json.loads(row[0])), mandate_from_json(row[1])

    def _record(self, state, event, day, kind, evidence, legs):
        if sum(v for _, v in legs) or state.cash < 0 or any(q < 0 for q in state.positions.values()):
            raise ValueError("unbalanced or insolvent posting")
        state.version += 1
        evidence = dict(evidence, version=state.version)
        self.db.execute("INSERT INTO events VALUES(?,?,?,?,?)", (state.account,event,day.isoformat(),kind,canonical(evidence)))
        self.db.executemany("INSERT INTO journal VALUES(?,?,?,?,?)",
                            [(state.account,event,i,book,v) for i,(book,v) in enumerate(legs)])
        self.db.execute("UPDATE accounts SET state=? WHERE id=?", (canonical(state),state.account))
        self.db.execute("INSERT INTO outbox VALUES(?,?,?)", (state.account,event,canonical({"kind":kind,"day":day})))

    def exists(self, account, event):
        return self.db.execute("SELECT 1 FROM events WHERE account=? AND id=?", (account,event)).fetchone() is not None

    def flow(self, account, event, day, amount):
        if type(amount) is not int or amount == 0:
            raise ValueError("invalid cash flow")
        with self.transaction():
            state, _ = self.get(account)
            existing = self.db.execute("SELECT kind,evidence FROM events WHERE account=? AND id=?", (account,event)).fetchone()
            if existing:
                if existing[0] != "flow" or json.loads(existing[1])["amount"] != amount:
                    raise ValueError("conflicting event key")
                return
            state.cash += amount
            self._record(state,event,day,"flow",{"amount":amount},[("cash",amount),("capital",-amount)])

    def _fill(self, state, order, day, price, evidence):
        """Called by the gateway inside its locked authorization transaction."""
        q = order.quantity
        value, cost = q * price, fee(q * price)
        symbol = order.symbol
        qty, basis = state.positions.get(symbol,0), state.basis.get(symbol,0)
        legs = [("fees",cost)]
        if q > 0:
            state.cash -= value + cost
            state.basis[symbol] = basis + value
            legs.extend([("cash",-value-cost),("inventory",value)])
        else:
            if -q > qty:
                raise ValueError("short sale")
            removed = basis if -q == qty else basis * (-q) // qty
            state.basis[symbol] = basis - removed
            proceeds = -value - cost
            # Sale proceeds become available on the next supplied market session.
            due = (day + timedelta(days=1)).isoformat()
            state.settlements[due] = state.settlements.get(due,0) + proceeds
            legs.extend([("receivable",proceeds),("inventory",-removed),("realized",value+removed)])
        state.positions[symbol] = qty + q
        self._record(state,order.id,day,"fill",dict(evidence,symbol=symbol,quantity=q,price=price,fee=cost),legs)

    def lifecycle(self, account, snap, instruments):
        from .market import coupon_due
        with self.transaction():
            state, _ = self.get(account)
            due = [k for k in state.settlements if k <= snap.day.isoformat()]
            if due:
                amount = sum(state.settlements.pop(k) for k in due)
                state.cash += amount
                self._record(state,"settle-"+str(snap.day),snap.day,"settle",{},[("cash",amount),("receivable",-amount)])
            for symbol, q in list(state.positions.items()):
                if not q:
                    continue
                inst = instruments[symbol]
                event = f"income-{symbol}-{snap.day}"
                income = q * coupon_due(inst,snap.day)
                if income and not self.exists(account,event):
                    state.cash += income
                    self._record(state,event,snap.day,"coupon",{"symbol":symbol},[("cash",income),("income",-income)])
                if inst.maturity and inst.maturity <= snap.day:
                    principal = inst.face * q
                    basis = state.basis.pop(symbol)
                    state.positions.pop(symbol)
                    state.cash += principal
                    self._record(state,f"redeem-{symbol}",snap.day,"redemption",{"symbol":symbol,"quantity":-q},
                                 [("cash",principal),("inventory",-basis),("realized",basis-principal)])

    def daily_pnl(self, state, snap, previous, instruments):
        """Opening units earn the close-to-close change. Intraday trades earn only post-fill moves."""
        opening = dict(state.positions)
        pnl = {}
        flows = 0
        prices = snap.prices
        rows = self.db.execute("SELECT id,kind,evidence FROM events WHERE account=? AND day=?",
                               (state.account,snap.day.isoformat()))
        for event_id, kind, raw in rows:
            event = json.loads(raw)
            if kind in ("deposit","flow"):
                flows += event["amount"]
            elif kind in ("fill","redemption","coupon"):
                symbol = event["symbol"]
                pnl.setdefault(symbol,0)
                if kind == "coupon":
                    # Recover the actual payment from the journal, including positions sold today.
                    payment = self.db.execute("SELECT amount FROM journal WHERE account=? AND event=? AND book='cash'",
                                              (state.account,event_id)).fetchone()
                    pnl[symbol] += payment[0]
                else:
                    quantity = event["quantity"]
                    opening[symbol] = opening.get(symbol,0) - quantity
                    price = event["price"] if kind == "fill" else instruments[symbol].face
                    pnl[symbol] += quantity*(prices[symbol]-price)-event.get("fee",0)
        if previous:
            prior_prices = previous.prices
            for symbol,quantity in opening.items():
                if quantity:
                    pnl[symbol] = pnl.get(symbol,0)+quantity*(prices[symbol]-prior_prices[symbol])
        return pnl, flows

    def close(self):
        self.db.close()
