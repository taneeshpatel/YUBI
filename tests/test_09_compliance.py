import unittest
from datetime import date
from aegis.gateway import Gateway,Rejected
from aegis.market import sample_market
from aegis.mandates import profiles
from aegis.ledger import Ledger


class Guardian(unittest.TestCase):
    def setUp(self):
        self.l = Ledger()
        self.m = list(profiles(3))[2]
        self.l.open(self.m)
        market = sample_market(end=date(2024,1,3))
        self.days = list(market.stream())[-3:]
        self.g = Gateway(self.l,market.instruments)

    def tearDown(self):
        self.l.close()

    def test_bound_approval(self):
        a = self.m.account
        s,t,_ = self.days
        with self.assertRaises(Rejected):
            self.g.authorize(a,s,"EQ-TECH",999999,"bad")
        p = self.g.authorize(a,s,"EQ-TECH",10,"test")
        with self.assertRaises(Rejected):
            self.g.execute("another",p.id,t)
        with self.assertRaises(Rejected):
            self.g.execute(a,p.id,s)
        self.assertEqual(self.g.execute(a,p.id,t),"filled")
        self.assertEqual(self.g.execute(a,p.id,t),"duplicate")
        self.assertEqual(self.l.get(a)[0].positions,{"EQ-TECH":10})

    def test_changed_cash_invalidates(self):
        a = self.m.account
        s,t,_ = self.days
        p = self.g.authorize(a,s,"EQ-TECH",10,"test")
        self.l.flow(a,"withdraw",s.day,-100)
        self.assertEqual(self.g.execute(a,p.id,t),"rejected:STALE_APPROVAL")
