import unittest
from datetime import date
from aegis.market import sample_market
from aegis.mandates import profiles
from aegis.ledger import Ledger
from aegis.replay import run


class Replay(unittest.TestCase):
    def test_hash_and_resume(self):
        market = sample_market(end=date(2024,2,7))
        def replay(l):
            return run(l,market,profiles(3),end=date(2024,2,7))
        l = Ledger()
        a = replay(l)
        second = Ledger()
        self.addCleanup(second.close)
        self.addCleanup(l.close)
        for b in (replay(l),replay(second)):
            self.assertEqual(a["run_sha256"],b["run_sha256"])
        self.assertGreater(a["audit"]["fills_checked"],0)
        self.assertFalse(a["audit"]["findings"])
