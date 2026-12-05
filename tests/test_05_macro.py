import unittest
from datetime import date,timedelta
from aegis.market import sample_market
from aegis.intelligence import Release,NewsEvent,macro


class Regimes(unittest.TestCase):
    def test_release_and_source_gates(self):
        s = next(sample_market(end=date(2023,8,1)).stream())
        ahead = Release("policy_rate_change_bps",100,s.day+timedelta(days=1),"fixture")
        self.assertTrue(macro(s,[ahead],[NewsEvent(s.day,"","rate-rise",3)]).fallback)
        self.assertEqual(macro(s,[Release(ahead.series,100,s.day,"fixture")]).regime,"defensive")
