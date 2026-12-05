import unittest
from aegis.surveillance import persistence,time_weighted


class Surveillance(unittest.TestCase):
    def test_monthly_escalation_and_flow_adjustment(self):
        self.assertEqual([persistence([-.01]*n) for n in (1,3,6)],["observe","warn","investigate"])
        self.assertIsNone(persistence([-.01]*5+[.02]))
        self.assertAlmostEqual(time_weighted([(110,10),(121,0)],100),.1)
