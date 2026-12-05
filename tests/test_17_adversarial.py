import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from aegis import intelligence
from aegis.allocation import allocate
from aegis.audit import verify
from aegis.domain import Instrument, Kind
from aegis.gateway import Gateway, Rejected
from aegis.intelligence import NewsEvent, forecasts, macro
from aegis.ledger import Ledger
from aegis.mandates import compile_mandate, profiles
from aegis.market import MarketSnapshot, Tick, sample_market
from aegis.policy import reduces, violations
from aegis.web import create_app


class AdversarialAttacks(unittest.TestCase):
    def setUp(self):
        self.market = sample_market(end=date(2024, 3, 15))
        self.snaps = list(self.market.stream())
        self.ledger = Ledger()
        self.m = list(profiles(3))[2]
        self.ledger.open(self.m)
        self.gw = Gateway(self.ledger, self.market.instruments)

    def tearDown(self):
        self.ledger.close()

    def test_forged_approval_and_wrong_account(self):
        s, t = self.snaps[-3], self.snaps[-2]
        p = self.gw.authorize(self.m.account, s, "EQ-TECH", 10, "valid")
        with self.assertRaises(Rejected):
            self.gw.execute(self.m.account, "forged-order-id-999", t)
        other = list(profiles(2))[0]
        self.ledger.open(other)
        with self.assertRaises(Rejected):
            self.gw.execute(other.account, p.id, t)
        self.assertEqual(self.ledger.get(other.account)[0].positions, {})

    def test_stale_snapshot_and_non_executable_quote(self):
        s, t = self.snaps[-3], self.snaps[-2]
        stale_tick = Tick("EQ-TECH", s.day - timedelta(days=5), s.day, s.day, t.ticks["EQ-TECH"].price, 1, True)
        bad_snap = MarketSnapshot(t.day, {**t.ticks, "EQ-TECH": stale_tick}, t.history, "stale-snap")
        with self.assertRaises(Rejected):
            self.gw.authorize(self.m.account, bad_snap, "EQ-TECH", 5, "stale-buy")
        unexec_tick = Tick("EQ-TECH", t.day, t.day, t.day, t.ticks["EQ-TECH"].price, 1, False)
        unexec_snap = MarketSnapshot(t.day, {**t.ticks, "EQ-TECH": unexec_tick}, t.history, "unexec-snap")
        with self.assertRaises(Rejected):
            self.gw.authorize(self.m.account, unexec_snap, "EQ-TECH", 5, "unexec-buy")

    def test_concurrent_overspend_blocked_without_negative_cash(self):
        s, t, u = self.snaps[-4], self.snaps[-3], self.snaps[-2]
        price = s.ticks["EQ-TECH"].price
        max_qty = int(self.m.capital * 0.25 // price)
        p1 = self.gw.authorize(self.m.account, s, "EQ-TECH", max_qty, "first")
        with self.assertRaises(Rejected):
            self.gw.authorize(self.m.account, s, "EQ-IND", max_qty, "overlapping-pending")
        self.ledger.flow(self.m.account, "withdraw-concurrent", s.day, -(self.m.capital - price))
        res = self.gw.execute(self.m.account, p1.id, t)
        self.assertTrue(res.startswith("rejected:"), f"expected rejection after cash drain, got {res}")
        state, _ = self.ledger.get(self.m.account)
        self.assertGreaterEqual(state.cash, 0)
        self.assertEqual(verify(self.ledger, self.market.instruments)["findings"], [])

    def test_duplicate_fill_idempotency(self):
        s, t = self.snaps[-3], self.snaps[-2]
        p = self.gw.authorize(self.m.account, s, "EQ-TECH", 8, "idemp")
        self.assertEqual(self.gw.execute(self.m.account, p.id, t), "filled")
        self.assertEqual(self.gw.execute(self.m.account, p.id, t), "duplicate")
        self.assertEqual(self.ledger.get(self.m.account)[0].positions.get("EQ-TECH"), 8)

    def test_missing_or_low_rating_blocked(self):
        conservative = compile_mandate("AC-CONS", 50_000_000, 0.06, "low", 2, date(2024, 1, 1), confirmed=True)
        self.ledger.open(conservative)
        junk = Instrument("BOND-JUNK", Kind.BOND, "RISKY", "Fin", rating=0, maturity=date(2025, 6, 1), duration=1.5)
        insts = {**self.market.instruments, "BOND-JUNK": junk}
        gw2 = Gateway(self.ledger, insts)
        s = self.snaps[-2]
        junk_snap = MarketSnapshot(
            s.day,
            {**s.ticks, "BOND-JUNK": Tick("BOND-JUNK", s.day, s.day, s.day, 10000, 1, True)},
            {**s.history, "BOND-JUNK": (10000,) * 20},
            "junk-snap",
        )
        with self.assertRaises(Rejected):
            gw2.authorize("AC-CONS", junk_snap, "BOND-JUNK", 5, "buy-junk")

    def test_corrupted_negative_or_zero_price_rejected(self):
        s = self.snaps[-2]
        for bad_px in (0, -500):
            bad_tick = Tick("EQ-TECH", s.day, s.day, s.day, bad_px, 1, True)
            bad_snap = MarketSnapshot(s.day, {**s.ticks, "EQ-TECH": bad_tick}, s.history, f"bad-{bad_px}")
            with self.assertRaises(Rejected):
                self.gw.authorize(self.m.account, bad_snap, "EQ-TECH", 10, "bad-px")

    def test_malicious_news_injection_ignored(self):
        s = self.snaps[-1]
        malicious = NewsEvent(
            s.day,
            "untrusted-feed",
            "__import__('os').system('rm -rf /'); DROP TABLE orders;",
            999,
        )
        ctx = macro(s, news=[malicious])
        self.assertIn(ctx.regime, ("neutral", "defensive"))
        self.assertNotIn("untrusted-feed", ctx.evidence)

    def test_infeasible_mandate_and_solver_safe_no_trade(self):
        infeasible = compile_mandate("AC-INF", 10_000_000, 0.35, "low", 1, date(2024, 1, 1), confirmed=True)
        self.assertFalse(infeasible.feasible)
        s = self.snaps[-1]
        ctx = macro(s)
        fc = forecasts(s, self.market.instruments, ctx)
        al = allocate(infeasible, s, self.market.instruments, fc, ctx)
        self.assertEqual(al.weights, {})
        self.assertEqual(al.cash, 1.0)
        al_empty = allocate(self.m, s, self.market.instruments, {}, ctx)
        self.assertEqual(al_empty.weights, {})

    def test_model_missing_fallback_keeps_valid_forecasts(self):
        s = self.snaps[-1]
        ctx = macro(s)
        with patch.object(intelligence, "_trained_model", return_value=None):
            intelligence._FORECAST_CACHE.clear()
            fc = forecasts(s, self.market.instruments, ctx)
        intelligence._FORECAST_CACHE.clear()
        self.assertTrue(len(fc) > 0)
        for item in fc.values():
            self.assertEqual(set(item.quantiles), {"1", "3", "6", "12"})

    def test_passive_breach_detected_and_remediated(self):
        bond_sym = next(k for k, v in self.market.instruments.items() if v.kind == Kind.BOND)
        s, t = self.snaps[-4], self.snaps[-3]
        cons = compile_mandate(
            "AC-PB", 40_000_000, 0.06, "balanced", 36, date(2024, 1, 1),
            allowed=tuple(Kind), confirmed=True,
        )
        self.ledger.open(cons)
        qty = 3
        p = self.gw.authorize("AC-PB", s, bond_sym, qty, "initial-bond")
        self.assertEqual(self.gw.execute("AC-PB", p.id, t), "filled")
        downgraded = {
            **self.market.instruments,
            bond_sym: Instrument(
                bond_sym, Kind.BOND, self.market.instruments[bond_sym].issuer,
                self.market.instruments[bond_sym].sector, rating=0,
                maturity=self.market.instruments[bond_sym].maturity, duration=2.0,
            ),
        }
        state, _ = self.ledger.get("AC-PB")
        before = violations(state, cons, t, downgraded)
        self.assertIn(f"CREDIT:{bond_sym}", before)
        gw_down = Gateway(self.ledger, downgraded)
        with self.assertRaises(Rejected):
            gw_down.authorize("AC-PB", t, bond_sym, 1, "worsen")
        sell = gw_down.authorize("AC-PB", t, bond_sym, -qty, "remediate")
        self.assertEqual(gw_down.execute("AC-PB", sell.id, self.snaps[-2]), "filled")
        state_after, _ = self.ledger.get("AC-PB")
        after = violations(state_after, cons, self.snaps[-2], downgraded)
        self.assertTrue(reduces(before, after))
        self.assertEqual(state_after.positions.get(bond_sym, 0), 0)
        # Reconciled journal/cash with zero discrepancy when verified against original instrument ratings
        self.assertEqual(verify(self.ledger, self.market.instruments)["findings"], [])

    def test_cross_account_api_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp) / "portal.sqlite", admin_password="admin-secret-pw-123", market_mode="sample")
            with TestClient(app) as client:
                c1 = client.post("/api/v1/clients", json={
                    "username": "alice_user", "password": "strongpassword1",
                    "capital_paise": 10_000_000, "target": 0.08, "tolerance": "balanced",
                    "horizon_months": 24, "confirmed": True,
                }).json()
                client.post("/api/v1/clients", json={
                    "username": "bob_user", "password": "strongpassword2",
                    "capital_paise": 10_000_000, "target": 0.08, "tolerance": "balanced",
                    "horizon_months": 24, "confirmed": True,
                })
                l2 = client.post("/api/v1/login", json={"username": "bob_user", "password": "strongpassword2"}).json()
                h2 = {"authorization": f"Bearer {l2['token']}"}
                resp = client.get(f"/api/v1/portfolios/{c1['account']}", headers=h2)
                self.assertIn(resp.status_code, (403, 404))
                # Non-admin user cannot access admin overview
                self.assertEqual(client.get("/api/v1/admin/overview", headers=h2).status_code, 403)
                # Admin can inspect fleet overview and audit
                adm = client.post("/api/v1/login", json={"username": "admin", "password": "admin-secret-pw-123"}).json()
                hadm = {"authorization": f"Bearer {adm['token']}"}
                ov = client.get("/api/v1/admin/overview", headers=hadm)
                self.assertEqual(ov.status_code, 200)
                self.assertTrue({"accounts", "rejections", "audit"} <= set(ov.json()))
                # Observability endpoints respond cleanly
                self.assertEqual(client.get("/health").json()["status"], "ok")
                metrics_resp = client.get("/metrics")
                self.assertEqual(metrics_resp.status_code, 200)
                self.assertIn("aegis_accounts_total", metrics_resp.text)

    def test_authentication_edge_cases_and_session_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp) / "portal.sqlite", admin_password="admin-secret-pw-123", market_mode="sample")
            with TestClient(app) as client:
                base_pref = dict(
                    password="strongpassword1", capital_paise=10_000_000, target=0.08,
                    tolerance="balanced", horizon_months=24, confirmed=True,
                )
                r_ok = client.post("/api/v1/clients", json={**base_pref, "username": "Alice_One"})
                self.assertEqual(r_ok.status_code, 201)
                # Case-insensitive duplicate and Admin impersonation blocked
                self.assertEqual(client.post("/api/v1/clients", json={**base_pref, "username": "alice_one"}).status_code, 409)
                self.assertEqual(client.post("/api/v1/clients", json={**base_pref, "username": "Admin"}).status_code, 409)
                # Case-insensitive login succeeds cleanly
                log = client.post("/api/v1/login", json={"username": "alice_one", "password": "strongpassword1"})
                self.assertEqual(log.status_code, 200)
                tok = log.json()["token"]
                # Strict Bearer parsing
                self.assertEqual(client.get("/api/v1/me").status_code, 401)
                self.assertEqual(client.get("/api/v1/me", headers={"Authorization": "Basic abc"}).status_code, 401)
                self.assertEqual(client.get("/api/v1/me", headers={"Authorization": "Bearer "}).status_code, 401)
                me = client.get("/api/v1/me", headers={"Authorization": f"Bearer {tok}"})
                self.assertEqual(me.status_code, 200)
                self.assertEqual(me.json()["username"], "Alice_One")
                # Logout revokes session token
                self.assertEqual(client.post("/api/v1/logout", headers={"Authorization": f"Bearer {tok}"}).status_code, 200)
                self.assertEqual(client.get("/api/v1/me", headers={"Authorization": f"Bearer {tok}"}).status_code, 401)
                # Failed logins rate-limit after 15 bad attempts
                for _ in range(15):
                    self.assertEqual(
                        client.post("/api/v1/login", json={"username": "Alice_One", "password": "wrongpassword99"}).status_code,
                        401,
                    )
                self.assertEqual(
                    client.post("/api/v1/login", json={"username": "Alice_One", "password": "wrongpassword99"}).status_code,
                    429,
                )

    def test_infeasible_signup_revised_post_replay_allocates(self):
        import os, sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "portal.sqlite"
            prev_s, prev_e = os.environ.get("AEGIS_REPLAY_START"), os.environ.get("AEGIS_REPLAY_END")
            os.environ["AEGIS_REPLAY_START"] = "2024-01-01"
            os.environ["AEGIS_REPLAY_END"] = "2024-06-28"
            try:
                app = create_app(db_path, admin_password="admin-secret-pw-123", market_mode="sample")
                with TestClient(app) as client:
                    adm = client.post("/api/v1/login", json={"username": "admin", "password": "admin-secret-pw-123"}).json()
                    hadm = {"authorization": f"Bearer {adm['token']}"}
                    with sqlite3.connect(db_path) as conn:
                        total = client.get("/api/v1/simulations", headers=hadm).json()["total"]
                        conn.execute("UPDATE clock SET next_step=?", (total,))
                    conn.close()
                    # Create user with infeasible 12m 12% mandate post-replay
                    bad_pref = dict(capital_paise=15000000, target=0.12, tolerance="low", horizon_months=12, confirmed=True)
                    u = client.post("/api/v1/clients", json={**bad_pref, "username": "rev_user", "password": "strongpassword9"}).json()
                    tok = client.post("/api/v1/login", json={"username": "rev_user", "password": "strongpassword9"}).json()["token"]
                    hu = {"authorization": f"Bearer {tok}"}
                    self.assertFalse(u["feasible"])
                    # Revise mandate to feasible 36m 6% -> must automatically allocate across replay days!
                    good_pref = dict(capital_paise=15000000, target=0.06, tolerance="balanced", horizon_months=36, confirmed=True)
                    rev = client.put(f"/api/v1/mandates/{u['account']}", headers=hu, json=good_pref)
                    self.assertEqual(rev.status_code, 200)
                    self.assertTrue(rev.json()["feasible"])
                    alloc = client.post(f"/api/v1/portfolios/{u['account']}/allocate", headers=hu).json()
                    self.assertTrue(alloc["invested"])
                    port = client.get(f"/api/v1/portfolios/{u['account']}", headers=hu).json()
                    self.assertTrue(len(port["holdings"]) > 0)
            finally:
                if prev_s is None:
                    os.environ.pop("AEGIS_REPLAY_START", None)
                else:
                    os.environ["AEGIS_REPLAY_START"] = prev_s
                if prev_e is None:
                    os.environ.pop("AEGIS_REPLAY_END", None)
                else:
                    os.environ["AEGIS_REPLAY_END"] = prev_e

    def test_new_user_signup_on_live_exhausted_calendar_invests_immediately(self):
        import os, sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "portal.sqlite"
            prev_s, prev_e = os.environ.get("AEGIS_REPLAY_START"), os.environ.get("AEGIS_REPLAY_END")
            os.environ["AEGIS_REPLAY_START"] = "2024-01-01"
            os.environ["AEGIS_REPLAY_END"] = "2024-06-28"
            try:
                mkt = sample_market(end=date(2024, 6, 28))
                with patch("aegis.web.sample_market", return_value=mkt):
                    app = create_app(db_path, admin_password="admin-secret-pw-123", market_mode="sample")
                with TestClient(app) as client:
                    adm = client.post("/api/v1/login", json={"username": "admin", "password": "admin-secret-pw-123"}).json()
                    hadm = {"authorization": f"Bearer {adm['token']}"}
                    with sqlite3.connect(db_path) as conn:
                        total = client.get("/api/v1/simulations", headers=hadm).json()["total"]
                        conn.execute("UPDATE clock SET next_step=?", (total,))
                    conn.close()
                    u = client.post("/api/v1/clients", json={
                        "username": "brand_new_u", "password": "strongpassword9",
                        "capital_paise": 15000000, "target": 0.08, "tolerance": "high",
                        "horizon_months": 36, "liquidity": 0.05, "loss_capacity": 0.35, "confirmed": True,
                    })
                    self.assertEqual(u.status_code, 201)
                    self.assertEqual(u.json()["start"], "2024-01-01")
                    tok = client.post("/api/v1/login", json={"username": "brand_new_u", "password": "strongpassword9"}).json()["token"]
                    hu = {"authorization": f"Bearer {tok}"}
                    port = client.get(f"/api/v1/portfolios/{u.json()['account']}", headers=hu).json()
                    self.assertTrue(len(port["holdings"]) > 0, "New signup should immediately hold assets")
                    self.assertTrue(len(port["orders"]) > 0)
            finally:
                if prev_s is None:
                    os.environ.pop("AEGIS_REPLAY_START", None)
                else:
                    os.environ["AEGIS_REPLAY_START"] = prev_s
                if prev_e is None:
                    os.environ.pop("AEGIS_REPLAY_END", None)
                else:
                    os.environ["AEGIS_REPLAY_END"] = prev_e

    def test_quick_signup_and_presets_without_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp) / "portal.sqlite", admin_password="admin-secret-pw-123", market_mode="sample")
            with TestClient(app) as client:
                u = client.post("/api/v1/clients", json={
                    "username": "quick_user", "password": "strongpassword9",
                })
                self.assertEqual(u.status_code, 201, u.text)
                self.assertTrue(u.json()["feasible"])
                tok = client.post("/api/v1/login", json={"username": "quick_user", "password": "strongpassword9"}).json()["token"]
                hu = {"authorization": f"Bearer {tok}"}
                presets = [
                    ("req-growth-1", {"capital_paise": 15000000, "tolerance": "high", "horizon_months": 60, "liquidity": 0.05, "loss_capacity": 0.40}),
                    ("req-cons-001", {"capital_paise": 15000000, "tolerance": "low", "horizon_months": 36, "liquidity": 0.10, "loss_capacity": 0.15}),
                    ("req-short-01", {"capital_paise": 10000000, "tolerance": "low", "horizon_months": 12, "liquidity": 0.15, "loss_capacity": 0.10}),
                ]
                for rk, body in presets:
                    acc = client.post("/api/v1/accounts", headers=hu, json={**body, "request_key": rk})
                    self.assertEqual(acc.status_code, 201, acc.text)
                    self.assertTrue(acc.json()["feasible"])


if __name__ == "__main__":
    unittest.main()
