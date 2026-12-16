import unittest
from datetime import datetime, timedelta, timezone

from core.guards import (
    check_instrument_eligibility,
    check_stale_quote,
    make_client_order_id,
    normalize_ticker,
    round_tick,
)


class TestGuards(unittest.TestCase):
    def test_preserve_ns_bo_and_tick_rounding(self):
        self.assertEqual(normalize_ticker(" reliance.ns "), "RELIANCE.NS")
        self.assertEqual(normalize_ticker("tcs.bo"), "TCS.BO")
        self.assertEqual(round_tick(1272.13, 0.05, "nearest"), 1272.15)
        self.assertEqual(round_tick(1272.13, 0.05, "down"), 1272.10)
        self.assertEqual(round_tick(1272.11, 0.05, "up"), 1272.15)

    def test_client_order_id_deterministic(self):
        cid1 = make_client_order_id("2026-12-16", "RELIANCE.NS", "orb", 3)
        cid2 = make_client_order_id("2026-12-16", "reliance.ns", "ORB", 3)
        self.assertEqual(cid1, "20261216-RELIANCE_NS-orb-3")
        self.assertEqual(cid1, cid2)

    def test_t2t_and_circuit_limits(self):
        ok, _ = check_instrument_eligibility("RELIANCE.NS", series="BE", ltp=1270.0)
        self.assertFalse(ok)
        ok, _ = check_instrument_eligibility("RELIANCE.NS", series="EQ", ltp=1390.0, upper_circuit=1400.0, lower_circuit=1150.0)
        self.assertFalse(ok)
        ok, _ = check_instrument_eligibility("RELIANCE.NS", series="EQ", ltp=1270.0, upper_circuit=1400.0, lower_circuit=1150.0)
        self.assertTrue(ok)

    def test_stale_quote_rejected(self):
        now = datetime(2026, 12, 16, 4, 30, 0, tzinfo=timezone.utc)
        self.assertTrue(check_stale_quote(now - timedelta(seconds=5), now, 10)[0])
        self.assertFalse(check_stale_quote(now - timedelta(seconds=15), now, 10)[0])
        self.assertFalse(check_stale_quote(now + timedelta(seconds=10), now, 10)[0])


if __name__ == "__main__":
    unittest.main()
