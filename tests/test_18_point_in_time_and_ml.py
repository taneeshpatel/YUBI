import json
import unittest
from datetime import date, timedelta
from pathlib import Path

from aegis.allocation import compare_strategies
from aegis.audit import verify
from aegis.domain import Kind
from aegis.gateway import Gateway
from aegis.intelligence import NewsEvent, Release, compare_regimes, forecasts, macro, validate_forecasts
from aegis.ledger import Ledger
from aegis.mandates import profiles
from aegis.market import MarketSnapshot, Tick, sample_market
from aegis.research import compute_technicals, investigate_universe
from aegis.risk import shrinkage_cov, var_backtest


class PointInTimeAndMLTests(unittest.TestCase):
    def test_future_macro_and_news_fail_closed(self):
        snaps = list(sample_market(end=date(2024, 2, 15)).stream())
        s = snaps[-1]
        future_rel = Release("policy_rate_change_bps", 125.0, s.day + timedelta(days=1), "RBI")
        future_news = NewsEvent(s.day + timedelta(days=2), "BSE", "downgrade", 3)
        ctx = macro(s, releases=[future_rel], news=[future_news])
        self.assertTrue(ctx.fallback)
        self.assertEqual(ctx.evidence, ())
        self.assertEqual(len(ctx.regime_probs), 3)

    def test_coupon_and_bond_maturity_reconciliation(self):
        m = list(profiles(3))[2]
        market = sample_market(end=date(2024, 6, 30))
        snaps = list(market.stream())
        bond_sym = next(k for k, v in market.instruments.items() if v.kind == Kind.BOND)
        bond = market.instruments[bond_sym]
        l = Ledger()
        l.open(m)
        gw = Gateway(l, market.instruments)
        eligible = [x for x in snaps if x.day >= m.start]
        s, t = eligible[0], eligible[1]
        p = gw.authorize(m.account, s, bond_sym, 5, "buy-bond")
        self.assertEqual(gw.execute(m.account, p.id, t), "filled")
        if bond.maturity is not None:
            mat_snap = MarketSnapshot(
                bond.maturity,
                {**t.ticks, bond_sym: Tick(bond_sym, bond.maturity, bond.maturity, bond.maturity, t.ticks[bond_sym].price)},
                t.history,
                "mat-snap",
            )
            l.lifecycle(m.account, mat_snap, market.instruments)
        state, _ = l.get(m.account)
        if bond.maturity is not None:
            self.assertEqual(state.positions.get(bond_sym, 0), 0)
        self.assertEqual(verify(l, market.instruments)["findings"], [])
        l.close()

    def test_quant_regime_strategy_and_var_backtest(self):
        market = sample_market(end=date(2024, 8, 30))
        snaps = list(market.stream())
        reg_cmp = compare_regimes(snaps[-120:])
        self.assertGreater(reg_cmp["sessions"], 50)
        m = list(profiles(3))[2]
        ctx = macro(snaps[-1])
        fc = forecasts(snaps[-1], market.instruments, ctx)
        strat_cmp = compare_strategies(m, snaps[-1], market.instruments, fc, ctx)
        self.assertTrue({"full", "mv", "hrp", "momentum", "periodic"} <= set(strat_cmp))
        bt = var_backtest(snaps[-140:])
        self.assertGreater(bt["observations"], 30)
        self.assertLessEqual(bt["exceedance_rate"], 0.25)
        syms = [k for k in list(market.instruments)[:4]]
        cov = shrinkage_cov(snaps[-1].history, syms)
        self.assertIsNotNone(cov)
        self.assertEqual(len(cov), len(syms))

    @unittest.skipUnless(
        Path("data/private/real_bundle/manifest.json").exists() and Path("models/agent2_v1/metrics.json").exists(),
        "Real Indian market bundle and trained model artifacts not present locally",
    )
    def test_real_bundle_and_ml_model_out_of_sample(self):
        from aegis.real_data import real_market

        metrics = json.loads(Path("models/agent2_v1/metrics.json").read_text(encoding="utf-8"))
        self.assertIn("multi_horizon_validation_2024", metrics)
        self.assertEqual(set(metrics["multi_horizon_validation_2024"]), {"1m", "3m", "6m", "12m"})
        market, _, _, _ = real_market()
        self.assertGreaterEqual(len(market.instruments), 25)
        snaps_2025 = [s for s in market.stream() if date(2025, 1, 1) <= s.day <= date(2025, 12, 31)]
        val = validate_forecasts(snaps_2025, market.instruments, horizon=21)
        self.assertGreater(val["observations"], 50)
        self.assertLess(val["mean_absolute_error"], val["naive_mae"])
        self.assertGreater(val["rank_correlation"], 0.0)
        # Verify Agent 2 Technical + Fundamental investigation engine
        s = snaps_2025[-1]
        ctx = macro(s)
        fc = forecasts(s, market.instruments, ctx)
        dossiers = investigate_universe(s, market.instruments, fc, ctx)
        tcs = next(d for d in dossiers if d["symbol"] == "TCS")
        self.assertTrue(0 <= tcs["technicals"]["rsi_14"] <= 100)
        self.assertIsNotNone(tcs["fundamentals"]["roe"])
        self.assertIsNotNone(tcs["fundamentals"]["pe"])


if __name__ == "__main__":
    unittest.main()
