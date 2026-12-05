import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from aegis.domain import fee
from aegis.intelligence import forecasts, macro, model_as_of
from aegis.ledger import Ledger
from aegis.mandates import profiles
from aegis.market import sample_market
from aegis.web import create_app
from aegis.workflow import step


class ReviewRegressions(unittest.TestCase):
    def test_model_availability(self):
        for metadata in ({"available_from":"2025-01-01"}, {"test_window":"2025-01-01..2026-12-04"}):
            with patch("aegis.intelligence._trained_model",return_value=metadata):
                self.assertIsNone(model_as_of(date(2024,12,31)))
                self.assertIs(model_as_of(date(2025,1,1)),metadata)
        with patch("aegis.intelligence._trained_model",return_value={"version":"unknown"}):
            self.assertIsNone(model_as_of(date(2026,1,1)))

    def test_unscheduled_decision_is_persisted(self):
        ledger = Ledger()
        self.addCleanup(ledger.close)
        m = list(profiles(3))[2]
        ledger.open(m)
        market = sample_market(end=date(2024,1,2))
        snap = list(market.stream())[-1]
        ctx = macro(snap)
        trace = step(ledger,m,snap,market.instruments,ctx,forecasts(snap,market.instruments,ctx),1,False)
        self.assertEqual(trace["decision"],"authorized")
        saved = ledger.db.execute("SELECT data FROM traces WHERE account=?",(m.account,)).fetchone()
        self.assertEqual(json.loads(saved[0])["proposal"],trace["proposal"])

    def test_daily_pnl_reconciles_for_purchase_sale_and_withdrawal(self):
        ledger = Ledger()
        self.addCleanup(ledger.close)
        m = list(profiles(3))[2]
        ledger.open(m)
        market = sample_market(end=date(2024,1,4))
        prior,buy,sell = list(market.stream())[-3:]
        for day,previous,q in ((buy,prior,5),(sell,buy,-5)):
            state,_ = ledger.get(m.account)
            opening = state.value(previous.prices)
            order = SimpleNamespace(id=str(day.day),symbol="EQ-TECH",quantity=q)
            with ledger.transaction():
                ledger._fill(state,order,day.day,day.prices[order.symbol],{})
            ledger.flow(m.account,"withdraw-"+str(day.day),day.day,-121)
            state,_ = ledger.get(m.account)
            pnl,flows = ledger.daily_pnl(state,day,previous,market.instruments)
            self.assertEqual(sum(pnl.values()),state.value(day.prices)-opening-flows)
            if q>0:
                self.assertEqual(pnl[order.symbol],-fee(q*day.prices[order.symbol]))

    def test_exhausted_calendar_preserves_funding_and_evidence(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,AEGIS_REPLAY_START="2025-01-01",AEGIS_REPLAY_END="2025-01-03"):
            path = Path(tmp)/"portal.sqlite"
            market = sample_market(end=date(2025,1,3))
            with patch("aegis.web.sample_market",return_value=market):
                app = create_app(path,"local-test-password","sample")
            with TestClient(app) as client:
                ledger = Ledger(path)
                try:
                    ledger.db.execute("UPDATE clock SET next_step=3")
                    prefs = dict(capital_paise=15000000,target=.06,tolerance="balanced",horizon_months=36,confirmed=True)
                    creds = dict(username="fund-owner",password="local-user-password")
                    mandate = client.post("/api/v1/clients",json={**prefs,**creds}).json()
                    account = mandate["account"]
                    self.assertEqual(mandate["start"],"2025-01-03")
                    token = client.post("/api/v1/login",json=creds).json()["token"]
                    headers = {"Authorization":"Bearer "+token}
                    def evidence():
                        return [ledger.db.execute(f"SELECT * FROM {table} WHERE account=?",(account,)).fetchall()
                                for table in ("snapshots","traces","approvals")]
                    before = evidence()
                    self.assertTrue(all(before))
                    self.assertEqual(client.put("/api/v1/mandates/"+account,json=prefs,headers=headers).status_code,200)
                    result = client.post("/api/v1/portfolios/"+account+"/allocate",headers=headers)
                    self.assertFalse(result.json()["invested"])
                    self.assertEqual(before,evidence())
                finally:
                    ledger.close()
