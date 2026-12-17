import unittest
from datetime import datetime, timezone

from adapters.paper_broker import PaperBroker


class TestPaperBroker(unittest.TestCase):
    def test_idempotency_and_partial_fill_sl_recalc(self):
        broker = PaperBroker(initial_cash=50000.0)
        now = datetime(2026, 12, 16, 4, 15, tzinfo=timezone.utc)

        # Partial fill: 10 of 20 shares
        o1 = broker.submit_bracket_order("cid-1", "RELIANCE.NS", 20, 1250.0, 1240.0, 1270.0, fill_qty=10, now_utc=now)
        self.assertFalse(o1["duplicate"])
        self.assertEqual(o1["fill_qty"], 10)
        self.assertEqual(o1["stop_qty"], 10)
        self.assertEqual(broker.positions["RELIANCE.NS"]["stop_qty"], 10)
        self.assertEqual(broker.cash, 50000.0 - 12500.0)

        # Duplicate clientOrderId does NOT double-buy
        o2 = broker.submit_bracket_order("cid-1", "RELIANCE.NS", 20, 1250.0, 1240.0, 1270.0, fill_qty=10, now_utc=now)
        self.assertTrue(o2["duplicate"])
        self.assertEqual(broker.positions["RELIANCE.NS"]["qty"], 10)

    def test_reconciliation_and_flatten(self):
        broker = PaperBroker(initial_cash=50000.0)
        broker.submit_bracket_order("cid-2", "TCS.NS", 5, 3500.0, 3470.0, 3560.0)
        self.assertTrue(broker.reconcile({"TCS.NS": 5})[0])
        ok, diffs = broker.reconcile({"TCS.NS": 3})
        self.assertFalse(ok)
        self.assertEqual(len(diffs), 1)

        closed = broker.flatten_all({"TCS.NS": 3550.0})
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["pnl"], 250.0)
        self.assertEqual(broker.positions, {})
        self.assertEqual(broker.cash, 50250.0)

    def test_auto_exit_on_stop_and_target(self):
        broker = PaperBroker(initial_cash=50000.0)
        broker.submit_bracket_order("cid-s", "RELIANCE.NS", 10, 1000.0, 990.0, 1020.0)
        broker.submit_bracket_order("cid-t", "TCS.NS", 5, 2000.0, 1980.0, 2040.0)
        # RELIANCE hits stop (989), TCS hits target (2045)
        closed = broker.check_exits({"RELIANCE.NS": 989.0, "TCS.NS": 2045.0})
        reasons = {c["symbol"]: c["reason"] for c in closed}
        self.assertEqual(reasons["RELIANCE.NS"], "EXIT_STOP")
        self.assertEqual(reasons["TCS.NS"], "EXIT_TARGET")
        self.assertEqual(broker.positions, {})
        self.assertEqual(broker.realized_pnl, (989.0 - 1000.0) * 10 + (2045.0 - 2000.0) * 5)
        self.assertLess(closed[0]["net_pnl"], closed[0]["pnl"])

    def test_short_sell_bracket_and_exits(self):
        broker = PaperBroker(initial_cash=50000.0)
        o = broker.submit_bracket_order("cid-short", "SBIN.NS", 10, 800.0, 808.0, 784.0, side="SELL")
        self.assertEqual(o["side"], "SELL")
        closed = broker.check_exits({"SBIN.NS": 782.0})
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["reason"], "EXIT_TARGET")
        self.assertEqual(closed[0]["pnl"], 180.0)
        self.assertEqual(broker.cash, 50180.0)


if __name__ == "__main__":
    unittest.main()
