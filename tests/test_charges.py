import os
import unittest

from core.charges import calculate_intraday_charges, net_reward_risk
from core.config import ConfigError, load_config


class TestConfigAndCharges(unittest.TestCase):
    def test_load_small_step_config(self):
        cfg = load_config("config/small_step.json")
        self.assertEqual(cfg["budget"], 50000)
        self.assertEqual(cfg["max_loss_per_trade_inr"], 500)
        self.assertEqual(cfg["flat_by"], "15:15")
        self.assertTrue(cfg["paper"])

    def test_live_lock_blocks_paper_false_without_env(self):
        tmp = "config/_tmp_live_test.json"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write('{"paper": false, "budget": 50000, "max_loss_per_trade_inr": 500, '
                    '"max_daily_loss_inr": 1500, "min_order_inr": 500, "max_order_inr": 25000, '
                    '"tick_size": 0.05, "min_reward_risk_net": 1.5, '
                    '"no_entries_before": "09:30", "no_entries_after": "15:00", "flat_by": "15:15"}')
        try:
            os.environ.pop("ENABLE_LIVE_TRADING", None)
            with self.assertRaises(ConfigError):
                load_config(tmp)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    def test_intraday_charges_and_net_rr(self):
        c = calculate_intraday_charges(buy_value=20000.0, sell_value=20400.0)
        self.assertGreater(c["total_charges"], 10.0)
        self.assertEqual(c["stt"], 5.0)
        self.assertEqual(c["stamp_duty"], 1.0)

        # Good 2R trade passes 1.5 net R:R
        good = net_reward_risk(entry=1000.0, stop=990.0, target=1020.0, qty=20, min_rr_net=1.5)
        self.assertTrue(good["passes"])
        self.assertGreater(good["net_rr"], 1.5)

        # Tight scalp where charges eat R:R below 1.5 fails
        tight = net_reward_risk(entry=1000.0, stop=998.0, target=1003.0, qty=5, min_rr_net=1.5)
        self.assertFalse(tight["passes"])

        # Short (SELL) 2R trade passes 1.5 net R:R
        short_good = net_reward_risk(entry=1000.0, stop=1010.0, target=980.0, qty=20, min_rr_net=1.5, side="SELL")
        self.assertTrue(short_good["passes"])
        self.assertGreater(short_good["net_rr"], 1.5)


if __name__ == "__main__":
    unittest.main()
