import unittest
from datetime import date
from aegis.allocation import Allocation
from aegis.ledger import Portfolio
from aegis.market import sample_market
from aegis.mandates import profiles
from aegis.recovery import options


class Recovery(unittest.TestCase):
    def test_hold_and_horizon_exit(self):
        m = next(profiles())
        market = sample_market(end=date(2024,1,1))
        s = market.as_of(m.start)
        state = Portfolio(m.account,m.capital,positions={"EQ-TECH":1})
        goal = Allocation({},1,0,.1,"exit")
        self.assertEqual(options(state,m,s,market.instruments,goal,[],50)[0].quantity,0)
        self.assertEqual(options(state,m,s,market.instruments,goal,["horizon"],1)[0].quantity,-1)
