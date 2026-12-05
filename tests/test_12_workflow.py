import unittest
from datetime import date
from unittest.mock import patch
from aegis.workflow import step
from aegis.intelligence import forecasts,macro
from aegis.market import sample_market
from aegis.mandates import profiles
from aegis.ledger import Ledger


class Orchestration(unittest.TestCase):
    def test_recovery_and_duplicate_checkpoint(self):
        l = Ledger()
        m = list(profiles(3))[2]
        l.open(m)
        market = sample_market(end=date(2024,1,2))
        s,t = list(market.stream())[-2:]
        def tick(s):
            ctx = macro(s)
            return step(l,m,s,market.instruments,ctx,forecasts(s,market.instruments,ctx),1,True)
        with patch("aegis.workflow.Gateway.authorize",side_effect=TimeoutError("risk timeout")):
            self.assertEqual(tick(s)["decision"],"hold")
        self.assertEqual(tick(s),"duplicate")
        self.assertEqual(tick(t)["decision"],"authorized")
        self.assertEqual(l.db.execute("SELECT count(*) FROM approvals").fetchone()[0],1)
        l.close()
