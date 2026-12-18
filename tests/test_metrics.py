import unittest

from core.metrics import deflated_sharpe_ratio, evaluate_trades


class TestMetrics(unittest.TestCase):
    def test_dsr_penalizes_multiple_trials(self):
        rets = [0.005, -0.002, 0.004, 0.003, -0.001, 0.006, 0.002, -0.002, 0.004, 0.003] * 3
        single = deflated_sharpe_ratio(rets, n_trials=1)
        many = deflated_sharpe_ratio(rets, n_trials=500)
        self.assertGreater(single["dsr"], many["dsr"])

    def test_evaluate_trades_metrics(self):
        pnls = [400.0, -250.0, 450.0, -250.0, 500.0, 350.0]
        res = evaluate_trades(pnls, initial_capital=50000.0, n_trials=2)
        self.assertEqual(res["trades"], 6)
        self.assertGreater(res["profit_factor"], 2.0)
        self.assertGreater(res["win_rate_pct"], 60.0)
        self.assertGreater(res["max_drawdown_pct"], 0.0)


if __name__ == "__main__":
    unittest.main()
