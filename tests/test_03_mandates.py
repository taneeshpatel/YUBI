import unittest
from datetime import date
from aegis.mandates import compile_mandate, profiles


class Suitability(unittest.TestCase):
    def test_profiles_and_conflicts(self):
        clients = list(profiles())
        self.assertEqual(len({m.account for m in clients}), 50)
        self.assertTrue(any(not m.feasible for m in clients))
        self.assertTrue(any(m.feasible for m in clients))
        with self.assertRaises(ValueError):
            compile_mandate("a", 1000, .06, "high", 3, date.today())
        m = compile_mandate("a", 1000, .15, "high", 1, date(2024,1,31), capacity=.02, confirmed=True)
        self.assertLessEqual(m.equity_cap, .05)
        self.assertEqual(m.end, date(2024,2,29))
        self.assertFalse(m.feasible)
