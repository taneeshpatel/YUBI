import unittest
from datetime import date, timedelta
from aegis.domain import Instrument, Kind, Proposal, digest, fee


class Contracts(unittest.TestCase):
    def test_identity_units_and_costs(self):
        day = date(2024, 1, 1)
        p = Proposal("A", 1, 1, "X", 2, day, day + timedelta(days=4), "market", "risk", "event")
        self.assertEqual(p.id, digest(p))
        self.assertEqual((fee(10000), fee(1)), (5, 1))
        with self.assertRaises(ValueError):
            Instrument("F", Kind.FUND, "A", "F")
        with self.assertRaises(ValueError):
            Proposal("A", 1, 1, "X", 0, day, day, "market", "risk", "event")
