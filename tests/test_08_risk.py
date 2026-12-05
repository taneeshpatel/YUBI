import unittest
from datetime import date
from aegis.market import sample_market
from aegis.ledger import Portfolio
from aegis.mandates import profiles
from aegis.risk import assess


class Risk(unittest.TestCase):
    def test_shocks_tail_and_seed(self):
        m = list(profiles(2))[1]
        market = sample_market(end=date(2024,1,1))
        s = market.as_of(m.start)
        state = Portfolio(m.account,s.prices["EQ-TECH"],positions={"EQ-TECH":1})
        r = assess(state,m,s,market.instruments)
        self.assertEqual(r,assess(state,m,s,market.instruments))
        self.assertAlmostEqual(r.scenarios["equity_crash"],.175)
        self.assertGreaterEqual(r.cvar95,r.var95)
        self.assertEqual(r.horizon_days,(m.end-s.day).days)
