import unittest
from datetime import date
from aegis.market import sample_market
from aegis.intelligence import forecasts,macro,validate_forecasts


class Predictions(unittest.TestCase):
    def test_horizons_and_forward_labels(self):
        m = sample_market(end=date(2024,1,31))
        snaps = list(m.stream())
        self.assertFalse(forecasts(snaps[0],m.instruments,macro(snaps[0])))
        for f in forecasts(snaps[-1],m.instruments,macro(snaps[-1])).values():
            self.assertEqual(set(f.quantiles),{"1","3","6","12"})
            self.assertTrue(all(a <= b <= c for a,b,c in f.quantiles.values()))
        metrics = validate_forecasts(snaps,m.instruments)
        self.assertGreater(metrics["observations"],0)
        self.assertTrue(0<= metrics["interval_coverage"] <= 1)
