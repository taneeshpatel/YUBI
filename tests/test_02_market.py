import unittest
from datetime import date
from aegis.market import Market, Tick, sample_market
from aegis.domain import Kind, Instrument


class PointInTime(unittest.TestCase):
    def test_revision_and_quarantine(self):
        a, b, c = [date(2024, 1, d) for d in (1, 2, 3)]
        old = Tick("A", a, a, a, 100)
        revision = Tick("A", a, b, c, 200, 2)
        market = Market([Instrument("A", Kind.EQUITY, "I", "S")], [old, revision, Tick("A", b, b, b, -1)])
        self.assertEqual(market.as_of(b).prices, {"A":100})
        self.assertEqual(market.as_of(c).prices, {"A":200})
        self.assertEqual(len(market.quarantine), 1)
        self.assertEqual(market.as_of(c).id, market.as_of(c).id)
