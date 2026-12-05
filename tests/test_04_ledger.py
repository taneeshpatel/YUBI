import unittest
from aegis.mandates import profiles
from aegis.ledger import Ledger


class Accounting(unittest.TestCase):
    def test_retry_rollback_and_isolation(self):
        l = Ledger()
        a,b = list(profiles(2))
        l.open(a)
        l.open(b)
        for _ in range(2):
            l.flow(a.account,"evt",a.start,-100)
        with self.assertRaises(ValueError):
            l.flow(a.account,"evt",a.start,-55)
        with self.assertRaises(ValueError):
            l.flow(a.account,"too-much",a.start,-a.capital)
        self.assertEqual(l.get(a.account)[0].cash,a.capital-100)
        self.assertEqual(l.get(b.account)[0].cash,b.capital)
        self.assertEqual(l.db.execute("SELECT SUM(amount) FROM journal").fetchone()[0],0)
        self.assertFalse(l.exists(a.account,"too-much"))
        l.close()
