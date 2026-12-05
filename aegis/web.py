"""Local single-worker FastAPI portal for the fictional market replay."""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .audit import verify
from .domain import Kind, canonical
from .intelligence import forecasts,macro
from .ledger import Ledger
from .mandates import compile_mandate,profiles,planning_ceiling
from .market import sample_market
from .real_data import INSTRUMENT_META, has_real_sources, real_market
from .research import investigate_universe
from .risk import assess
from .workflow import step


class Credentials(BaseModel):
    username: str = Field(min_length=3,max_length=60,pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=10,max_length=200)


class Preferences(BaseModel):
    capital_paise: int = Field(default=15_000_000,ge=100,le=10**14)
    target: float | None = Field(default=None,ge=0,le=1)
    tolerance: Literal["low","balanced","high"] = "balanced"
    horizon_months: int = Field(default=36,ge=1,le=480)
    liquidity: float = Field(default=.1,ge=0,le=1)
    loss_capacity: float = Field(default=.3,gt=0,le=1)
    confirmed: bool = True


class Signup(Credentials,Preferences):
    pass


class NewAccount(Preferences):
    label: str = Field(default="",max_length=80)
    request_key: str = Field(min_length=8,max_length=80)


class CashFlow(BaseModel):
    amount_paise: int = Field(ge=-10**14,le=10**14)
    event: str = Field(min_length=8,max_length=80)


def password_hash(password,salt):
    return hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),300000).hex()


def create_app(path=None,admin_password=None,market_mode=None):
    path = Path(path or os.environ.get("AEGIS_DB","runs/portal.sqlite"))
    lock,stop = threading.Lock(),threading.Event()
    worker = None
    mode = market_mode or os.environ.get("AEGIS_MARKET","auto")
    if mode=="real" or (mode=="auto" and has_real_sources()):
        market,releases,news_events,meta = real_market()
        source_label = meta["source"]
    else:
        market = sample_market(end=date(2026,12,31))
        releases,news_events = (),()
        source_label = "Synthetic market · seed 17"
    replay_start = date.fromisoformat(os.environ.get("AEGIS_REPLAY_START","2024-01-01"))
    replay_end = date.fromisoformat(os.environ.get("AEGIS_REPLAY_END","2025-12-31"))
    calendar = {s.day:s for s in market.stream() if s.day>=replay_start}
    days = [s for day,s in calendar.items() if day<=replay_end]
    calendar_has_post_days = bool(calendar and days and max(calendar) > days[-1].day)
    backfill_new = os.environ.get("AEGIS_PORTAL_BACKFILL","").lower() in ("1","true","yes") or (len(days) >= 30 and not calendar_has_post_days)
    failed = None
    attempts = defaultdict(deque)
    def connection():
        return Ledger(path)

    @asynccontextmanager
    async def lifespan(app):
        path.parent.mkdir(parents=True,exist_ok=True)
        l = connection()
        l.db.executescript("""
          CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY, salt TEXT, hash TEXT, account TEXT);
          CREATE TABLE IF NOT EXISTS owners(account TEXT PRIMARY KEY REFERENCES accounts(id), name TEXT REFERENCES users(name),
              label TEXT NOT NULL, request_key TEXT, UNIQUE(name,request_key));
          INSERT OR IGNORE INTO owners(account,name,label) SELECT account,name,name FROM users WHERE account IS NOT NULL;
          CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY,name TEXT REFERENCES users(name),expires REAL);
          CREATE TABLE IF NOT EXISTS clock(id INTEGER PRIMARY KEY CHECK(id=1),next_step INTEGER);
          INSERT OR IGNORE INTO clock VALUES(1,0);
        """)
        if not l.db.execute("SELECT 1 FROM users WHERE name='admin'").fetchone():
            key = admin_password or os.environ.get("AEGIS_ADMIN_PASSWORD") or secrets.token_urlsafe(18)
            if not admin_password and not os.environ.get("AEGIS_ADMIN_PASSWORD"):
                print(f"First-run local administrator password: {key}",flush=True)
            salt = secrets.token_hex(16)
            l.db.execute("INSERT INTO users VALUES('admin',?,?,NULL)",(salt,password_hash(key,salt)))
        if not l.db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
            for m in profiles():
                l.open(m)
        if clock(l) >= len(days) and backfill_new:
            for (aid,) in l.db.execute("SELECT id FROM accounts WHERE id NOT LIKE 'AC-%' ORDER BY id").fetchall():
                repair_uninvested(l,aid)
        l.close()
        yield
        stop.set()
        if worker:
            worker.join(timeout=15)

    app = FastAPI(title="AEGIS simulation",version="1.0",lifespan=lifespan)
    def db():
        l = connection()
        try:
            yield l
        finally:
            l.close()

    # Async dependencies keep each SQLite connection on the request's event-loop thread.
    async def session_db():
        l = connection()
        try:
            yield l
        finally:
            l.close()

    async def identity(authorization:str=Header(default=""),l=Depends(session_db)):
        if not authorization.startswith("Bearer "):
            raise HTTPException(401,"Sign in to continue",headers={"WWW-Authenticate":"Bearer"})
        token = authorization[7:].strip()
        if not token:
            raise HTTPException(401,"Sign in to continue",headers={"WWW-Authenticate":"Bearer"})
        row = l.db.execute("SELECT u.name,u.account FROM sessions s JOIN users u ON u.name=s.name WHERE s.hash=? AND s.expires>?",
                           (hashlib.sha256(token.encode()).hexdigest(),time.time())).fetchone()
        if not row:
            raise HTTPException(401,"Sign in to continue",headers={"WWW-Authenticate":"Bearer"})
        return dict(row)

    def access(user,account,l):
        if user["account"] is not None and not l.db.execute(
            "SELECT 1 FROM owners WHERE account=? AND name=?",(account,user["name"])).fetchone():
            raise HTTPException(403,"This account is private")

    def admin(user):
        if user["name"]!="admin" or user["account"] is not None:
            raise HTTPException(403,"Administrator access required")

    def clock(l):
        return l.db.execute("SELECT next_step FROM clock WHERE id=1").fetchone()[0]

    def current(l):
        return days[max(0,clock(l)-1)]

    def last_session(l,account):
        row = l.db.execute("SELECT MAX(day) FROM snapshots WHERE account=?",(account,)).fetchone()
        return date.fromisoformat(row[0]) if row[0] else None

    def account_market(l,account):
        last = last_session(l,account)
        return calendar[max(current(l).day,last)] if last else current(l)

    def effective_start(idx):
        if idx >= len(days) and backfill_new:
            return days[0].day
        return days[min(idx,len(days)-1)].day

    def repair_uninvested(l,account):
        state,old = l.get(account)
        if not old.feasible or state.paused or state.cash <= 0:
            return
        if not (clock(l) >= len(days) and backfill_new):
            return
        if l.db.execute("SELECT 1 FROM events WHERE account=? AND kind='fill'",(account,)).fetchone():
            return
        last = last_session(l,account)
        if old.start < days[-1].day and (last is None or last < days[-1].day):
            return
        start_d = days[0].day
        if old.end <= start_d:
            return
        fixed = compile_mandate(
            account,old.capital,old.target,old.tolerance,old.horizon,start_d,
            liquidity=old.cash_floor,capacity=old.loss_capacity,confirmed=True,allowed=old.allowed,version=old.version,
        )
        if not fixed.feasible:
            return
        with l.transaction():
            l.db.execute("UPDATE accounts SET mandate=? WHERE id=?",(canonical(fixed),account))
            l.db.execute("DELETE FROM snapshots WHERE account=?",(account,))
            l.db.execute("DELETE FROM traces WHERE account=?",(account,))
            l.db.execute("DELETE FROM approvals WHERE account=? AND status='pending'",(account,))
            initial_allocation(l,account)

    def initial_allocation(l,account):
        state,m = l.get(account)
        if not m.feasible or state.paused or state.cash<=0:
            return
        nav = state.value(account_market(l,account).prices)
        if any(state.positions.values()) and (nav<=0 or state.cash/nav <= m.cash_floor+.12):
            return
        last = last_session(l,account)
        post_replay = clock(l) >= len(days)
        # A decision and a later executable quote are distinct even after the shared replay ends.
        if post_replay and m.start < days[-1].day:
            sessions = [s for s in days if s.day >= m.start and (last is None or s.day > last) and s.day < m.end]
        else:
            sessions = [s for d,s in calendar.items() if d>=max(current(l).day,m.start)
                        and (last is None or d>last) and d<m.end]
            if not post_replay:
                sessions = sessions[:2]
        prev = last
        for snap in sessions:
            ctx = macro(snap,releases,news_events)
            index = snap.history["INDEX"][-1]/days[0].history["INDEX"][-1]
            review = prev is None or snap.day.month != prev.month
            step(l,m,snap,market.instruments,ctx,forecasts(snap,market.instruments,ctx),
                 1+(index-1)*m.equity_cap,review)
            prev = snap.day
            if not post_replay and any(l.get(account)[0].positions.values()):
                break

    def rate_limit(request,bucket="auth",limit=20,record=True):
        key = (request.client.host if request.client else "local", bucket)
        recent = attempts[key]
        while recent and recent[0]<time.monotonic()-60:
            recent.popleft()
        if len(recent)>=limit:
            raise HTTPException(429,"Try again in a minute")
        if record:
            recent.append(time.monotonic())

    def _record_attempt(request,bucket):
        key = (request.client.host if request.client else "local", bucket)
        attempts[key].append(time.monotonic())

    @app.post("/api/v1/login")
    async def login(body:Credentials,request:Request,l=Depends(session_db)):
        rate_limit(request,"login-fail",limit=15,record=False)
        uname = body.username.strip()
        row = l.db.execute("SELECT * FROM users WHERE name=?",(uname,)).fetchone()
        if not row:
            matches = l.db.execute("SELECT * FROM users WHERE lower(name)=lower(?)",(uname,)).fetchall()
            if len(matches) == 1:
                row = matches[0]
        salt = row["salt"] if row else "00"*16
        candidate = password_hash(body.password,salt)
        if not row or not hmac.compare_digest(row["hash"],candidate):
            _record_attempt(request,"login-fail")
            raise HTTPException(401,"Invalid sign-in details",headers={"WWW-Authenticate":"Bearer"})
        key = secrets.token_urlsafe(32)
        now = time.time()
        l.db.execute("DELETE FROM sessions WHERE expires<=?",(now,))
        l.db.execute("INSERT INTO sessions VALUES(?,?,?)",(hashlib.sha256(key.encode()).hexdigest(),row["name"],now+8*3600))
        return {"token":key,"account":row["account"],"username":row["name"],"role":"admin" if row["account"] is None else "customer"}

    @app.get("/api/v1/me")
    async def me(user=Depends(identity)):
        return {"username":user["name"],"account":user["account"],"role":"admin" if user["account"] is None else "customer"}

    @app.post("/api/v1/logout")
    async def logout(authorization:str=Header(default=""),user=Depends(identity),l=Depends(session_db)):
        token = authorization[7:].strip()
        l.db.execute("DELETE FROM sessions WHERE hash=?",(hashlib.sha256(token.encode()).hexdigest(),))
        return {"signed_out":True}

    @app.post("/api/v1/clients",status_code=201)
    async def signup(body:Signup,request:Request,l=Depends(session_db)):
        rate_limit(request,"signup",limit=20,record=True)
        uname = body.username.strip()
        with l.transaction():
            if uname.lower() == "admin" or l.db.execute("SELECT 1 FROM users WHERE lower(name)=lower(?)",(uname,)).fetchone():
                raise HTTPException(409,"Username already taken")
            idx = clock(l)
            account = "U-"+secrets.token_hex(6)
            start_day = effective_start(idx)
            m = make_mandate(body,account,start_day)
            l.open(m)
            salt = secrets.token_hex(16)
            l.db.execute("INSERT INTO users VALUES(?,?,?,?)",(uname,salt,password_hash(body.password,salt),account))
            l.db.execute("INSERT INTO owners(account,name,label) VALUES(?,?,?)",(account,uname,uname))
            initial_allocation(l,account)
        return m

    @app.get("/api/v1/accounts")
    async def directory(user=Depends(identity),l=Depends(session_db)):
        return [dict(r) for r in l.db.execute(
            "SELECT a.id, COALESCE(o.label,a.id) AS label FROM accounts a LEFT JOIN owners o ON o.account=a.id "
            "WHERE ? IS NULL OR o.name=? ORDER BY a.rowid DESC",(user["account"],user["name"]))]

    @app.post("/api/v1/accounts",status_code=201)
    async def add_account(body:NewAccount,user=Depends(identity),l=Depends(session_db)):
        label = body.label.strip() or f"{body.tolerance.title()} Portfolio"
        with l.transaction():
            prior = l.db.execute("SELECT account FROM owners WHERE name=? AND request_key=?",
                                 (user["name"],body.request_key)).fetchone()
            if prior:
                return l.get(prior[0])[1]
            account = "U-"+secrets.token_hex(6)
            idx = clock(l)
            day = effective_start(idx)
            m = make_mandate(body,account,day)
            l.open(m)
            l.db.execute("INSERT INTO owners VALUES(?,?,?,?)",(account,user["name"],label,body.request_key))
            initial_allocation(l,account)
        return m

    def default_target(body):
        eq = min({"low":.18,"balanced":.5,"high":.78}[body.tolerance],body.loss_capacity/.4,1-body.liquidity)
        if body.horizon_months <= 12:
            eq = min(eq,.15)
        ceil = planning_ceiling(body.liquidity,eq,tuple(k.value for k in Kind))
        base = {"low":.06,"balanced":.08,"high":.10}[body.tolerance]
        return round(min(base,max(0.0,ceil-0.001)),4)

    def make_mandate(body,account,day,version=1):
        try:
            target = default_target(body) if body.target is None else body.target
            return compile_mandate(account,body.capital_paise,target,body.tolerance,body.horizon_months,day,
                liquidity=body.liquidity,capacity=body.loss_capacity,confirmed=body.confirmed,version=version)
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc

    @app.get("/api/v1/clients")
    async def clients(user=Depends(identity),l=Depends(session_db),offset:int=Query(0,ge=0),limit:int=Query(100,ge=1,le=500)):
        if user["account"]:
            return [r[0] for r in l.db.execute("SELECT account FROM owners WHERE name=? ORDER BY account LIMIT ? OFFSET ?",(user["name"],limit,offset))]
        return [r[0] for r in l.db.execute("SELECT id FROM accounts ORDER BY id LIMIT ? OFFSET ?",(limit,offset))]

    @app.get("/api/v1/mandates/{account}")
    async def mandate(account:str,user=Depends(identity),l=Depends(session_db)):
        access(user,account,l)
        return l.get(account)[1]

    @app.put("/api/v1/mandates/{account}")
    async def change(account:str,body:Preferences,user=Depends(identity),l=Depends(session_db)):
        access(user,account,l)
        with l.transaction():
            state,old = l.get(account)
            if old.capital!=body.capital_paise:
                raise HTTPException(422,"Use a cash flow to change capital")
            has_fills = bool(l.db.execute("SELECT 1 FROM events WHERE account=? AND kind='fill'",(account,)).fetchone())
            if not has_fills and clock(l) >= len(days) and backfill_new:
                day = effective_start(clock(l))
                l.db.execute("DELETE FROM snapshots WHERE account=?",(account,))
                l.db.execute("DELETE FROM traces WHERE account=?",(account,))
                l.db.execute("DELETE FROM approvals WHERE account=? AND status='pending'",(account,))
            else:
                day = max(old.start,account_market(l,account).day)
            new = make_mandate(body,account,day,old.version+1)
            l.db.execute("UPDATE accounts SET mandate=? WHERE id=?",(canonical(new),account))
            l._record(state,"policy-"+str(new.version),day,"mandate",{"old":old,"new":new},[])
            initial_allocation(l,account)
        return new

    @app.post("/api/v1/portfolios/{account}/allocate")
    async def allocate_cash(account:str,user=Depends(identity),l=Depends(session_db)):
        access(user,account,l)
        repair_uninvested(l,account)
        with l.transaction():
            state,m = l.get(account)
            if not m.feasible or state.paused:
                raise HTTPException(409,"Review the mandate or resume the account before allocating")
            initial_allocation(l,account)
            state,_ = l.get(account)
            return {"invested":any(state.positions.values())}

    @app.get("/api/v1/portfolios/{account}")
    async def portfolio(account:str,user=Depends(identity),l=Depends(session_db)):
        access(user,account,l)
        state,m = l.get(account)
        s = account_market(l,account)
        history = [dict(r) for r in l.db.execute("SELECT day,value,benchmark FROM snapshots WHERE account=? ORDER BY day",(account,))]
        traces = [dict(day=r[0],**json.loads(r[1])) for r in l.db.execute(
            "SELECT day,data FROM traces WHERE account=? ORDER BY day DESC LIMIT 20",(account,))]
        cal_days = sorted(d for d in calendar if d < s.day)
        prev_s = calendar[cal_days[-1]] if cal_days else None
        total_val = state.value(s.prices)
        last = last_session(l,account)
        next_session = next((d for d in calendar if d >= max(current(l).day,m.start)
                             and (last is None or d>last) and d<m.end),None)
        holdings = []
        attribution, external_flow = l.daily_pnl(state,s,prev_s,market.instruments)
        day_pnl = sum(attribution.values())
        for k,q in state.positions.items():
            if not q:
                continue
            px = s.prices[k]
            val = q*px
            cost = state.basis.get(k,0)
            avg_px = cost//q if q else 0
            pnl = val-cost
            d_pnl = attribution.get(k,0)
            holdings.append({"symbol":k,"name":INSTRUMENT_META.get(k,{}).get("name",market.instruments[k].issuer),
                             "kind":market.instruments[k].kind.value,"sector":market.instruments[k].sector,
                             "units":q,"avg_price":avg_px,"invested":cost,"price":px,"value":val,
                             "pnl":pnl,"pnl_pct":pnl/cost if cost>0 else 0.0,"day_pnl":d_pnl,
                             "weight":val/total_val if total_val>0 else 0.0})
        holdings.sort(key=lambda h:-h["value"])
        flows = sum(json.loads(r[0])["amount"] for r in l.db.execute("SELECT evidence FROM events WHERE account=? AND kind='flow'",(account,)))
        net_capital = m.capital+flows
        invested_cost = sum(h["invested"] for h in holdings)
        holdings_value = sum(h["value"] for h in holdings)
        orders = []
        for d_ev,ev_raw in l.db.execute("SELECT day,evidence FROM events WHERE account=? AND kind='fill' ORDER BY rowid DESC LIMIT 60",(account,)):
            ev = json.loads(ev_raw)
            sym = ev["symbol"]
            orders.append({"day":d_ev,"symbol":sym,"name":INSTRUMENT_META.get(sym,{}).get("name",sym),
                           "quantity":ev["quantity"],"price":ev["price"],"fee":ev["fee"],"value":abs(ev["quantity"]*ev["price"])})
        return {"account":account,"day":s.day,"value":total_val,"cash":state.cash,"unsettled":sum(state.settlements.values()),
                "net_capital":net_capital,"invested_cost":invested_cost,"holdings_value":holdings_value,
                "total_pnl":total_val-net_capital,"holdings_pnl":holdings_value-invested_cost,"day_pnl":day_pnl,"opening_value":total_val-day_pnl-external_flow,"next_allocation_session":next_session,
                "planning_ceiling":planning_ceiling(m.cash_floor,m.equity_cap,m.allowed),"paused":state.paused,
                "mandate":m,"holdings":holdings,"orders":orders,"history":history,"traces":traces}

    @app.post("/api/v1/portfolios/{account}/pause")
    async def pause(account:str,paused:bool,user=Depends(identity),l=Depends(session_db)):
        access(user,account,l)
        with l.transaction():
            state,_ = l.get(account)
            if state.paused!=paused:
                state.paused = paused
                l._record(state,f"pause-{state.version}",account_market(l,account).day,"pause",{"paused":paused},[])
        return {"paused":paused}

    @app.get("/api/v1/transactions/{account}")
    async def transactions(account:str,user=Depends(identity),l=Depends(session_db),offset:int=Query(0,ge=0),limit:int=Query(50,ge=1,le=200)):
        access(user,account,l)
        return [dict(day=r[0],kind=r[1],evidence=json.loads(r[2])) for r in l.db.execute(
            "SELECT day,kind,evidence FROM events WHERE account=? ORDER BY rowid DESC LIMIT ? OFFSET ?",(account,limit,offset))]

    @app.post("/api/v1/transactions/{account}")
    async def flow(account:str,body:CashFlow,user=Depends(identity),l=Depends(session_db)):
        access(user,account,l)
        try:
            l.flow(account,"user-"+body.event,account_market(l,account).day,body.amount_paise)
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc
        return {"cash":l.get(account)[0].cash}

    @app.get("/api/v1/alerts/{account}")
    async def alerts(account:str,user=Depends(identity),l=Depends(session_db)):
        access(user,account,l)
        return [dict(r) for r in l.db.execute("SELECT * FROM alerts WHERE account=? ORDER BY opened DESC LIMIT 200",(account,))]

    @app.get("/api/v1/risk/{account}")
    async def risk(account:str,user=Depends(identity),l=Depends(session_db)):
        access(user,account,l)
        state,m = l.get(account)
        return assess(state,m,account_market(l,account),market.instruments)

    @app.get("/api/v1/audit")
    async def audit(user=Depends(identity),l=Depends(session_db)):
        admin(user)
        return verify(l,market.instruments)

    @app.get("/api/v1/admin/overview")
    async def admin_overview(user=Depends(identity),l=Depends(session_db)):
        admin(user)
        audit_res = verify(l,market.instruments)
        snaps_last = {r[0]:r[1] for r in l.db.execute("SELECT account,MAX(day) FROM snapshots GROUP BY account")}
        alert_cnt = {r[0]:r[1] for r in l.db.execute("SELECT account,COUNT(*) FROM alerts WHERE closed IS NULL GROUP BY account")}
        fill_cnt = {r[0]:r[1] for r in l.db.execute("SELECT account,COUNT(*) FROM events WHERE kind='fill' GROUP BY account")}
        cur_prices = current(l).prices
        acct_rows = []
        for (aid,) in l.db.execute("SELECT id FROM accounts ORDER BY id"):
            st,mand = l.get(aid)
            last_d = snaps_last.get(aid)
            px = calendar[date.fromisoformat(last_d)].prices if (last_d and date.fromisoformat(last_d) in calendar) else cur_prices
            nav = st.value(px)
            ret = (nav - mand.capital) / mand.capital if mand.capital else 0.0
            acct_rows.append({
                "account":aid,
                "capital":mand.capital,
                "nav":nav,
                "cash":st.cash,
                "return_pct":round(ret,5),
                "target":mand.target,
                "tolerance":mand.tolerance,
                "feasible":mand.feasible,
                "paused":st.paused,
                "holdings":sum(1 for q in st.positions.values() if q),
                "fills":fill_cnt.get(aid,0),
                "open_alerts":alert_cnt.get(aid,0),
                "last_day":last_d,
            })
        rej_rows = []
        for row in l.db.execute("SELECT account,proposal,status FROM approvals WHERE status LIKE 'rejected:%' ORDER BY rowid DESC LIMIT 80"):
            prop = json.loads(row[1])
            rej_rows.append({
                "account":row[0],
                "day":prop.get("decided",""),
                "symbol":prop.get("symbol",""),
                "quantity":prop.get("quantity",0),
                "reason":row[2],
                "stage":"execution",
            })
        for row in l.db.execute("SELECT account,day,data FROM traces ORDER BY day DESC, rowid DESC LIMIT 200"):
            tr = json.loads(row[2])
            for att in tr.get("attempts",[]):
                rej_rows.append({
                    "account":row[0],
                    "day":row[1],
                    "symbol":att.get("symbol",""),
                    "quantity":0,
                    "reason":att.get("reason",""),
                    "stage":"compliance",
                })
        bench_path = Path("benchmarks/report.json")
        baselines = None
        if bench_path.exists():
            try:
                bdata = json.loads(bench_path.read_text(encoding="utf-8"))
                baselines = bdata.get("two_year_2024_2025_baselines_50_accounts") or bdata.get("year_2025_baselines_50_accounts")
            except Exception:
                baselines = None
        return {
            "accounts":acct_rows,
            "rejections":rej_rows[:100],
            "audit":audit_res,
            "baselines":baselines,
            "simulation":{"day":current(l).day,"completed":clock(l),"total":len(days),"source":source_label},
        }

    def one_day(l):
        with l.transaction():
            i = clock(l)
            if i>=len(days):
                return False
            s = days[i]
            ctx = macro(s,releases,news_events)
            fc = forecasts(s,market.instruments,ctx)
            review = not i or days[i-1].day.month!=s.day.month
            index = s.history["INDEX"][-1]/days[0].history["INDEX"][-1]
            for (a,) in l.db.execute("SELECT id FROM accounts ORDER BY id").fetchall():
                state,m = l.get(a)
                last = last_session(l,a)
                if last and last>=s.day:
                    continue
                first = last is None
                step(l,m,s,market.instruments,ctx,fc,1+(index-1)*m.equity_cap,review or first)
            l.db.execute("UPDATE clock SET next_step=? WHERE id=1",(i+1,))
        return True

    def background():
        nonlocal failed
        l = connection()
        try:
            while not stop.is_set() and one_day(l):
                stop.wait(.015)
        except Exception as exc:
            failed = str(exc)
        finally:
            l.close()

    @app.get("/api/v1/simulations")
    async def status(user=Depends(identity),l=Depends(session_db)):
        return {"day":current(l).day,"completed":clock(l),"total":len(days),"running":bool(worker and worker.is_alive()),
                "error":failed,"source":source_label}

    @app.post("/api/v1/simulations/{action}")
    async def control(action:Literal["start","pause","step"],user=Depends(identity),l=Depends(session_db)):
        nonlocal worker,failed
        admin(user)
        with lock:
            if action=="pause":
                stop.set()
            elif worker and worker.is_alive():
                raise HTTPException(409,"Replay is running")
            elif action=="step":
                one_day(l)
            else:
                failed = None
                stop.clear()
                worker = threading.Thread(target=background,daemon=True)
                worker.start()
        return await status(user,l)

    @app.get("/api/v1/simulations/progress")
    async def progress(user=Depends(identity)):
        import asyncio
        async def events():
            while True:
                l = connection()
                try:
                    data = await status(user,l)
                finally:
                    l.close()
                yield "data: "+canonical(data)+"\n\n"
                if not data["running"]:
                    break
                await asyncio.sleep(.5)
        return StreamingResponse(events(),media_type="text/event-stream")

    @app.exception_handler(KeyError)
    async def missing(request,exc):
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail":"Account or instrument unavailable"},status_code=404)

    @app.get("/api/v1/research")
    async def market_research(user=Depends(identity),l=Depends(session_db)):
        s = current(l)
        ctx = macro(s,releases,news_events)
        fc = forecasts(s,market.instruments,ctx)
        dossiers = investigate_universe(s,market.instruments,fc,ctx,INSTRUMENT_META)
        return {"day":s.day,"regime":ctx.regime,"model":next(iter(fc.values())).version if fc else "none","assets":dossiers}

    @app.get("/api/v1/market")
    async def imported_market():
        import sqlite3
        file = Path("data/private/nse_daily.sqlite")
        if not file.exists():
            return {"quotes":[],"bonds":0,"day":None}
        market_db = sqlite3.connect(file)
        try:
            market_db.row_factory = sqlite3.Row
            quotes = [dict(r) for r in market_db.execute("SELECT * FROM quotes WHERE day=(SELECT MAX(day) FROM quotes) ORDER BY symbol,series")]
            return {"quotes":quotes,"day":quotes[0]["day"] if quotes else None,"bonds":market_db.execute("SELECT COUNT(*) FROM bonds").fetchone()[0]}
        finally:
            market_db.close()

    @app.get("/health")
    async def health():
        return {"status":"ok","mode":"simulation"}

    @app.get("/metrics",response_class=PlainTextResponse)
    async def prometheus_metrics(l=Depends(session_db)):
        n_acct = l.db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        n_fills = l.db.execute("SELECT COUNT(*) FROM events WHERE kind='fill'").fetchone()[0]
        n_rej = l.db.execute("SELECT COUNT(*) FROM approvals WHERE status LIKE 'rejected:%'").fetchone()[0]
        n_alerts = l.db.execute("SELECT COUNT(*) FROM alerts WHERE closed IS NULL").fetchone()[0]
        comp = clock(l)
        aud = verify(l,market.instruments)
        nav_sum = sum(l.get(aid)[0].value(current(l).prices) for (aid,) in l.db.execute("SELECT id FROM accounts"))
        lines = [
            "# HELP aegis_accounts_total Number of managed accounts in ledger",
            "# TYPE aegis_accounts_total gauge",
            f"aegis_accounts_total {n_acct}",
            "# HELP aegis_fills_total Total executed fills recorded",
            "# TYPE aegis_fills_total counter",
            f"aegis_fills_total {n_fills}",
            "# HELP aegis_compliance_rejections_total Execution-level compliance rejections",
            "# TYPE aegis_compliance_rejections_total counter",
            f"aegis_compliance_rejections_total {n_rej}",
            "# HELP aegis_open_alerts_total Open surveillance alerts",
            "# TYPE aegis_open_alerts_total gauge",
            f"aegis_open_alerts_total {n_alerts}",
            "# HELP aegis_audit_findings_total Unreconciled or unauthorized ledger findings",
            "# TYPE aegis_audit_findings_total gauge",
            f"aegis_audit_findings_total {len(aud['findings'])}",
            "# HELP aegis_passive_breaches_open Open passive breach episodes",
            "# TYPE aegis_passive_breaches_open gauge",
            f"aegis_passive_breaches_open {aud['open_passive_episodes']}",
            "# HELP aegis_replay_completed_sessions Completed simulation sessions",
            "# TYPE aegis_replay_completed_sessions gauge",
            f"aegis_replay_completed_sessions {comp}",
            "# HELP aegis_replay_total_sessions Total configured replay sessions",
            "# TYPE aegis_replay_total_sessions gauge",
            f"aegis_replay_total_sessions {len(days)}",
            "# HELP aegis_portfolio_nav_paise_sum Sum of portfolio NAV across managed accounts in paise",
            "# TYPE aegis_portfolio_nav_paise_sum gauge",
            f"aegis_portfolio_nav_paise_sum {nav_sum}",
        ]
        return "\n".join(lines) + "\n"

    static = Path(__file__).with_name("static")
    @app.get("/")
    async def home():
        return FileResponse(static/"index.html")
    app.mount("/assets",StaticFiles(directory=static),name="assets")
    return app
