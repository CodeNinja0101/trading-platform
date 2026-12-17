"""Unit tests for causal regime, ATR(14), NR7, be2 trailing stops, and Nifty 500 Top-15 RVOL scanner."""

import unittest
from datetime import datetime, timedelta, timezone

from adapters.paper_broker import PaperBroker
from adapters.universe_scanner import compute_opening_rvol, select_top_rvol_symbols
from backtest.nse_2y_validation import monte_carlo_bootstrap
from core.config import load_config
from core.regime import compute_atr, compute_market_regime, is_nr7
from engine.orb_runner import evaluate_and_execute_orb


class TestRegimeAndScanner(unittest.TestCase):
    def test_atr14_and_nr7(self) -> None:
        daily = [{"h": 110.0 + i, "l": 100.0 + i, "c": 105.0 + i} for i in range(19)]
        # Make the 20th bar narrowest of last 7 (range = 2.0 < 10.0)
        daily.append({"h": 122.0, "l": 120.0, "c": 121.0})
        atr = compute_atr(daily, period=14)
        self.assertIsNotNone(atr)
        self.assertGreater(atr, 0.0)
        self.assertTrue(is_nr7(daily))

        # Wide bar breaks NR7
        daily.append({"h": 140.0, "l": 120.0, "c": 130.0})
        self.assertFalse(is_nr7(daily))

    def test_market_regime_gating(self) -> None:
        # Strong uptrend: closes rising steadily
        nifty_up = [{"c": 20000.0 + i * 50.0} for i in range(60)]
        vix_ok = [{"c": 14.0}]
        reg = compute_market_regime(nifty_up, vix_ok)
        self.assertTrue(reg["n_up"])
        self.assertTrue(reg["allow_long"])
        self.assertFalse(reg["allow_short"])

        # High VIX blocks both
        reg_hi_vix = compute_market_regime(nifty_up, [{"c": 28.5}])
        self.assertFalse(reg_hi_vix["allow_long"])
        self.assertFalse(reg_hi_vix["allow_short"])

    def test_be2_breakeven_exit(self) -> None:
        broker = PaperBroker(initial_cash=50000.0)
        broker.submit_bracket_order(
            "cid-be2", "TCS.NS", qty=10, entry_price=100.0, stop=95.0, target=110.0,
            side="BUY", be2_enabled=True,
        )
        # Price reaches +1R (105.0) -> stop moves to breakeven (100.0)
        ex1 = broker.check_exits({"TCS.NS": 105.0})
        self.assertEqual(ex1, [])
        self.assertTrue(broker.positions["TCS.NS"]["be2_armed"])
        self.assertEqual(broker.positions["TCS.NS"]["stop"], 100.0)

        # Pullback to 100.0 exits at breakeven instead of 95.0
        ex2 = broker.check_exits({"TCS.NS": 100.0})
        self.assertEqual(len(ex2), 1)
        self.assertEqual(ex2[0]["reason"], "EXIT_STOP")
        self.assertEqual(ex2[0]["pnl"], 0.0)

    def test_universe_scanner_top_rvol(self) -> None:
        rvol = compute_opening_rvol([{"v": 3000}, {"v": 3000}], [2000, 2000, 2000, 2000, 2000])
        self.assertEqual(rvol, 3.0)

        stats = {
            "A.NS": (2.5, 500.0),
            "B.NS": (1.2, 500.0),   # below min_rvol 1.5
            "C.NS": (4.0, 20.0),    # below min_price 50
            "D.NS": (3.2, 1200.0),
        }
        top = select_top_rvol_symbols(list(stats.keys()), lambda s: stats.get(s), top_n=2, min_rvol=1.5, min_price=50.0)
        self.assertEqual([x["symbol"] for x in top], ["D.NS", "A.NS"])

    def test_orb_runner_regime_and_nr7_block(self) -> None:
        cfg = load_config()
        cfg["require_nr7"] = True
        now_utc = datetime(2026, 12, 16, 4, 30, tzinfo=timezone.utc)  # 10:00 IST
        t0 = int(datetime(2026, 12, 16, 3, 45, tzinfo=timezone.utc).timestamp())
        bars = [
            {"t": t0, "o": 100, "h": 102, "l": 99, "c": 101, "v": 1000},
            {"t": t0 + 300, "o": 101, "h": 103, "l": 100, "c": 102, "v": 1000},
            {"t": t0 + 600, "o": 102, "h": 104, "l": 101, "c": 103, "v": 1000},
            {"t": t0 + 900, "o": 103, "h": 106, "l": 102, "c": 105, "v": 1500},
        ]
        quote = {"ltp": 105.0, "ts_utc": int(now_utc.timestamp()), "series": "EQ", "rvol": 2.0}
        non_nr7_daily = [{"h": 105, "l": 100, "c": 102}] * 6 + [{"h": 115, "l": 100, "c": 110}]
        broker = PaperBroker(initial_cash=50000.0)
        res = evaluate_and_execute_orb(
            "RELIANCE.NS", bars, quote, cfg, broker, {}, now_utc, daily_bars=non_nr7_daily
        )
        self.assertEqual(res["status"], "BLOCK")
        self.assertIn("NR7", res["reason"])

        # Regime block on BUY
        cfg["require_nr7"] = False
        res2 = evaluate_and_execute_orb(
            "RELIANCE.NS", bars, quote, cfg, broker, {}, now_utc,
            regime={"allow_long": False, "allow_short": True, "reason": "downtrend"},
        )
        self.assertEqual(res2["status"], "BLOCK")
        self.assertIn("regime blocks BUY", res2["reason"])

    def test_monte_carlo_bootstrap(self) -> None:
        mc = monte_carlo_bootstrap([200.0, -100.0, 250.0, -100.0, 300.0], iterations=200)
        self.assertIn("p5_net_inr", mc)
        self.assertIn("p95_max_dd_pct", mc)
        self.assertGreater(mc["prob_profit_pct"], 50.0)


if __name__ == "__main__":
    unittest.main()
