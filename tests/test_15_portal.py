import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from aegis.web import create_app


class Portal(unittest.TestCase):
    def test_onboard_isolate_replay_and_audit(self):
        with tempfile.TemporaryDirectory() as root, TestClient(create_app(Path(root)/"portal.db","admin-test-secret")) as c:
            data = dict(username="client.a",password="example-only-key",capital_paise=10000000,
                        target=.05,tolerance="balanced",horizon_months=36,confirmed=True)
            a = c.post("/api/v1/clients",json=data)
            self.assertEqual(a.status_code,201,a.text)
            account = a.json()["account"]
            def login(name,pwd):
                token = c.post("/api/v1/login",json={"username":name,"password":pwd}).json()["token"]
                return {"Authorization":"Bearer "+token}
            client = login(data["username"],data["password"])
            admin = login("admin","admin-test-secret")
            self.assertEqual(c.get("/api/v1/portfolios/AC-002",headers=client).status_code,403)
            self.assertEqual(c.post("/api/v1/simulations/step",headers=client).status_code,403)
            for _ in range(2):
                self.assertEqual(c.post("/api/v1/simulations/step",headers=admin).status_code,200)
            self.assertTrue(c.get("/api/v1/portfolios/"+account,headers=client).json()["holdings"])
            self.assertFalse(c.get("/api/v1/audit",headers=admin).json()["findings"])
            self.assertTrue(c.get("/api/v1/risk/"+account,headers=client).json()["paths"])
            self.assertEqual(c.get("/api/v1/clients").status_code,401)

    def test_multiple_accounts_controls_and_completed_replay(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"portal.db"
            with TestClient(create_app(path,"admin-test-secret")) as c:
                pref = dict(capital_paise=1000000,target=.05,tolerance="balanced",horizon_months=36,confirmed=True)
                def auth(name,password):
                    token = c.post("/api/v1/login",json=dict(username=name,password=password)).json()["token"]
                    return {"Authorization":"Bearer "+token}
                customer = {}
                for name in ("alice","bob"):
                    credentials = dict(username=name,password=name+"-example-pass")
                    self.assertEqual(c.post("/api/v1/clients",json=dict(**pref,**credentials)).status_code,201)
                    customer[name] = auth(name,credentials["password"])
                alice,bob = customer.values()
                admin = auth("admin","admin-test-secret")
                with sqlite3.connect(path) as conn:
                    total = c.get("/api/v1/simulations",headers=admin).json()["total"]
                    conn.execute("UPDATE clock SET next_step=?",(total,))
                conn.close()
                body = dict(pref,label="Education",request_key="request-key-01",target=.12,horizon_months=12)
                account = c.post("/api/v1/accounts",headers=alice,json=body).json()["account"]
                self.assertEqual(c.post("/api/v1/accounts",headers=alice,json=body).json()["account"],account)
                self.assertEqual(len(c.get("/api/v1/accounts",headers=alice).json()),2)
                self.assertEqual(len(c.get("/api/v1/accounts",headers=bob).json()),1)
                self.assertEqual(c.post("/api/v1/accounts",headers=admin,json=body).status_code,201)
                for route in ("portfolios","risk","alerts","transactions","mandates"):
                    self.assertEqual(c.get(f"/api/v1/{route}/{account}",headers=bob).status_code,403)
                    self.assertEqual(c.get(f"/api/v1/{route}/{account}",headers=alice).status_code,200)
                portfolio = "/api/v1/portfolios/"+account
                held = c.get(portfolio,headers=alice).json()
                self.assertFalse(held["mandate"]["feasible"])
                self.assertAlmostEqual(held["planning_ceiling"],.078)
                self.assertFalse(held["holdings"])
                self.assertEqual(c.post(portfolio+"/allocate",headers=alice).status_code,409)
                flow = "/api/v1/transactions/"+account
                for delta in (200,-200,-1000000):
                    r=c.post(flow,headers=alice,json=dict(amount_paise=delta,event="cash-move-"+str(delta)))
                    self.assertEqual(r.status_code,200,r.text)
                self.assertEqual(c.get("/api/v1/risk/"+account,headers=alice).status_code,200)
                self.assertEqual(c.post(flow,headers=alice,json=dict(amount_paise=-100,event="too-large")).status_code,409)
                self.assertEqual(c.put("/api/v1/mandates/"+account,headers=alice,json=pref).json()["version"],2)
                self.assertEqual(c.post(flow,headers=alice,json=dict(amount_paise=1000000,event="restore-cash")).status_code,200)
                allocation = c.post(portfolio+"/allocate",headers=alice)
                self.assertTrue(allocation.json()["invested"],allocation.text)
                invested = c.get(portfolio,headers=alice).json()
                self.assertGreater(invested["day"], "2025-12-31")
                self.assertTrue(invested["holdings"])
                self.assertEqual(c.post(portfolio+"/allocate",headers=alice).json(),{"invested":True})
                self.assertEqual(invested["holdings"],c.get(portfolio,headers=alice).json()["holdings"])
                self.assertEqual(c.get("/api/v1/simulations",headers=admin).json()["completed"],523)
                for paused in ("true","false"):
                    self.assertEqual(c.post(f"/api/v1/portfolios/{account}/pause?paused={paused}",headers=alice).json()["paused"],paused=="true")
                self.assertFalse(c.get("/api/v1/audit",headers=admin).json()["findings"])
                self.assertEqual(c.post("/api/v1/logout",headers=alice).status_code,200)
                self.assertEqual(c.get("/api/v1/accounts",headers=alice).status_code,401)
