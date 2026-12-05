import unittest
from datetime import date
from aegis.allocation import allocate
from aegis.market import sample_market
from aegis.mandates import profiles
from aegis.intelligence import macro,forecasts


class AllocationTest(unittest.TestCase):
    def test_constraints_and_infeasible(self):
        market = sample_market(end=date(2024,1,2))
        s = market.as_of(date(2024,1,2))
        ctx = macro(s)
        f = forecasts(s,market.instruments,ctx)
        for m in profiles():
            a = allocate(m,s,market.instruments,f,ctx)
            self.assertAlmostEqual(a.cash+sum(a.weights.values()),1)
            self.assertGreaterEqual(a.cash,m.cash_floor)
            equity = sum(w*market.instruments[k].equity_fraction for k,w in a.weights.items())
            self.assertLessEqual(equity,m.equity_cap+1e-9)
            if not m.feasible:
                self.assertFalse(a.weights)
