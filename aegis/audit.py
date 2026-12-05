"""Independent reader of execution evidence, positions and accounting postings."""
import json
from collections import Counter, defaultdict
from datetime import date
from .domain import digest,fee


def exposure_test(qty, cash, receivable, prices, terms, mandate, day):
    nav = cash+receivable+sum(n*prices[k] for k,n in qty.items() if n)
    if nav<=0:
        return {"NAV":1}
    breaches = {"CASH":mandate["cash_floor"]-cash/nav}
    sectors, issuers = Counter(),Counter()
    equity = 0
    for k,n in qty.items():
        if not n:
            continue
        i = terms[k]
        w = n*prices[k]/nav
        if n<0 or n%i.lot:
            breaches["UNITS:"+k] = abs(n)
        equity += (1 if i.kind=="equity" else i.equity_fraction)*w
        for s,f in i.sectors or [(i.sector,1)]:
            sectors[s] += f*w
        for s,f in i.issuers or [(i.issuer,1)]:
            issuers[s] += f*w
        if i.kind not in mandate["allowed"]:
            breaches["ASSET:"+k] = w
        if i.kind in ("gsec","bill","bond"):
            if i.rating<mandate["min_rating"]:
                breaches["CREDIT:"+k] = w
            if not i.maturity or not day<i.maturity<=date.fromisoformat(mandate["end"]):
                breaches["MATURITY:"+k] = w
    breaches.update({"ISSUER:"+k:w-mandate["issuer_cap"] for k,w in issuers.items()})
    breaches.update({"SECTOR:"+k:w-mandate["sector_cap"] for k,w in sectors.items()})
    breaches["EQUITY"] = equity-mandate["equity_cap"]
    return {k:round(v,10) for k,v in breaches.items() if v>1e-9}


def verify(ledger,instruments):
    db = ledger.db
    findings = []
    fills = 0
    for row in db.execute("SELECT account,event,SUM(amount) AS balance FROM journal GROUP BY account,event HAVING balance!=0"):
        findings.append(f"unbalanced {row[0]}/{row[1]}")
    for account,raw in db.execute("SELECT id,state FROM accounts ORDER BY id"):
        stored = json.loads(raw)
        balances,positions = Counter(),Counter()
        for book,v in db.execute("SELECT book,SUM(amount) FROM journal WHERE account=? GROUP BY book",(account,)):
            balances[book] = v
        for event,kind,day,data in db.execute("SELECT id,kind,day,evidence FROM events WHERE account=? ORDER BY rowid",(account,)):
            e = json.loads(data)
            if kind=="split":
                positions[e["symbol"]]+=e["quantity_change"]
            if kind in ("fill","redemption"):
                positions[e["symbol"]]+=e["quantity"]
            if kind!="fill":
                continue
            fills += 1
            a = db.execute("SELECT proposal,risk,status FROM approvals WHERE id=? AND account=?",(event,account)).fetchone()
            if not a:
                findings.append("missing approval "+event)
                continue
            p = json.loads(a[0])
            if (digest(p)!=event or p["risk_hash"]!=digest(json.loads(a[1])) or a[2]!="filled" or
                not p["decided"]<day<=p["expires"] or p["version"]+1!=e["version"] or
                p["policy"]!=e["policy"] or p["account"]!=account or p["quantity"]!=e["quantity"]
                or p["symbol"]!=e["symbol"] or e["fee"]!=fee(e["price"]*e["quantity"])
                or digest(e["post_risk"])!=e["risk"] or e["prices"][p["symbol"]]!=e["price"]):
                findings.append("authorization mismatch "+event)
            pre = e["pre_state"]
            qty = pre["positions"].copy()
            cash,rec = pre["cash"],sum(pre["settlements"].values())
            params = e["prices"],instruments,e["mandate"],date.fromisoformat(day)
            before = exposure_test(qty,cash,rec,*params)
            symbol,q = p["symbol"],p["quantity"]
            qty[symbol] = qty.get(symbol,0)+q
            value = q*e["price"]
            if q>0:
                cash -= value+e["fee"]
            else:
                rec -= value+e["fee"]
            after = exposure_test(qty,cash,rec,*params)
            if after and (q>0 or not any(after.get(k,0)<v for k,v in before.items()) or
                          any(v>before.get(k,0)+1e-9 for k,v in after.items())):
                findings.append("post-fill mandate "+event)
        if (balances["cash"]!=stored["cash"] or balances["inventory"]!=sum(stored["basis"].values())
            or balances["receivable"]!=sum(stored["settlements"].values()) or
            any(positions[k]!=stored["positions"].get(k,0) for k in positions.keys()|stored["positions"].keys())):
            findings.append("state reconciliation "+account)
    passive = db.execute("SELECT COUNT(*),SUM(closed IS NULL),MAX(julianday(COALESCE(closed,last_seen))-julianday(opened)) FROM alerts WHERE cause LIKE 'passive/%'").fetchone()
    return {"fills_checked":fills,"findings":findings,"passive_episodes":passive[0],
            "open_passive_episodes":passive[1] or 0,"longest_passive_days":int(passive[2] or 0)}
