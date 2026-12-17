import os
import shutil
import unittest
from datetime import datetime, timedelta, timezone

from adapters.paper_broker import PaperBroker
from core.audit import AuditLogger
from core.config import load_config
from engine.orb_runner import evaluate_and_execute_orb


class TestEndToEndReplay(unittest.TestCase):
    def setUp(self):
        self.log_dir = "logs_test_e2e"
        if os.path.exists(self.log_dir):
            shutil.rmtree(self.log_dir)

    def tearDown(self):
        if os.path.exists(self.log_dir):
            shutil.rmtree(self.log_dir)

    def test_orb_entry_and_1515_flatten_replay(self):
        cfg = load_config("config/small_step.json")
        audit = AuditLogger(log_dir=self.log_dir)
        broker = PaperBroker(initial_cash=cfg["budget"], audit=audit)
        local_positions = {}

        # 09:15 IST = 03:45 UTC
        base_utc = datetime(2026, 12, 16, 3, 45, tzinfo=timezone.utc)
        bars = [
            {"t": int((base_utc + timedelta(minutes=0)).timestamp()), "o": 1260.0, "h": 1265.0, "l": 1258.0, "c": 1262.0, "v": 100000},
            {"t": int((base_utc + timedelta(minutes=5)).timestamp()), "o": 1262.0, "h": 1266.0, "l": 1260.0, "c": 1264.0, "v": 90000},
            {"t": int((base_utc + timedelta(minutes=10)).timestamp()), "o": 1264.0, "h": 1268.0, "l": 1261.0, "c": 1265.0, "v": 95000},
            {"t": int((base_utc + timedelta(minutes=15)).timestamp()), "o": 1265.0, "h": 1274.0, "l": 1264.0, "c": 1272.0, "v": 150000},
        ]

        # At 09:35 IST (04:05 UTC), bar 3 (09:30-09:35) just closed above OR high 1268.0
        now_entry = datetime(2026, 12, 16, 4, 5, tzinfo=timezone.utc)
        quote = {"symbol": "RELIANCE.NS", "ltp": 1272.0, "series": "EQ", "upper_circuit": 1400.0, "lower_circuit": 1150.0, "ts_utc": now_entry}

        res = evaluate_and_execute_orb("RELIANCE.NS", bars, quote, cfg, broker, local_positions, now_entry, audit=audit)
        self.assertEqual(res["status"], "PASS")
        self.assertGreater(res["order"]["fill_qty"], 0)
        self.assertTrue(res["net_rr"]["passes"])
        self.assertIn("RELIANCE.NS", broker.positions)

        # At 15:15 IST (09:45 UTC), runner flattens open position automatically
        now_flat = datetime(2026, 12, 16, 9, 45, tzinfo=timezone.utc)
        quote_flat = {"symbol": "RELIANCE.NS", "ltp": 1280.0, "series": "EQ", "ts_utc": now_flat}
        res_flat = evaluate_and_execute_orb("RELIANCE.NS", bars, quote_flat, cfg, broker, local_positions, now_flat, audit=audit)
        self.assertEqual(res_flat["status"], "FLATTENED")
        self.assertEqual(broker.positions, {})
        self.assertGreater(broker.realized_pnl, 0)

        # Verify immutable JSONL audit log written
        audit_file = os.path.join(self.log_dir, "audit-2026-12-16.jsonl")
        self.assertTrue(os.path.exists(audit_file))
        with open(audit_file, encoding="utf-8") as f:
            lines = f.read().strip().splitlines()
        self.assertGreaterEqual(len(lines), 2)

    def test_late_breakout_blocked(self):
        cfg = load_config("config/small_step.json")
        broker = PaperBroker(initial_cash=cfg["budget"])
        base_utc = datetime(2026, 12, 16, 3, 45, tzinfo=timezone.utc)
        # Bar 3 breaks out at 09:35 IST, then bars 4, 5, 6 close -> 3 bars stale by 09:50 IST
        bars = [
            {"t": int((base_utc + timedelta(minutes=0)).timestamp()), "o": 1260.0, "h": 1265.0, "l": 1258.0, "c": 1262.0, "v": 100000},
            {"t": int((base_utc + timedelta(minutes=5)).timestamp()), "o": 1262.0, "h": 1266.0, "l": 1260.0, "c": 1264.0, "v": 90000},
            {"t": int((base_utc + timedelta(minutes=10)).timestamp()), "o": 1264.0, "h": 1268.0, "l": 1261.0, "c": 1265.0, "v": 95000},
            {"t": int((base_utc + timedelta(minutes=15)).timestamp()), "o": 1265.0, "h": 1274.0, "l": 1264.0, "c": 1272.0, "v": 150000},
            {"t": int((base_utc + timedelta(minutes=20)).timestamp()), "o": 1272.0, "h": 1275.0, "l": 1270.0, "c": 1273.0, "v": 80000},
            {"t": int((base_utc + timedelta(minutes=25)).timestamp()), "o": 1273.0, "h": 1275.0, "l": 1271.0, "c": 1274.0, "v": 70000},
        ]
        now_late = datetime(2026, 12, 16, 4, 15, tzinfo=timezone.utc)  # 09:45 IST (2 bars after trigger)
        quote = {"symbol": "RELIANCE.NS", "ltp": 1274.0, "series": "EQ", "ts_utc": now_late}
        res = evaluate_and_execute_orb("RELIANCE.NS", bars, quote, cfg, broker, {}, now_late)
        self.assertEqual(res["status"], "BLOCK")
        self.assertIn("late breakout", res["reason"])

    def test_short_orb_and_rvol_filter(self):
        cfg = load_config("config/small_step.json")
        broker = PaperBroker(initial_cash=cfg["budget"])
        base_utc = datetime(2026, 12, 16, 3, 45, tzinfo=timezone.utc)
        bars = [
            {"t": int((base_utc + timedelta(minutes=0)).timestamp()), "o": 1265.0, "h": 1268.0, "l": 1260.0, "c": 1262.0, "v": 100000},
            {"t": int((base_utc + timedelta(minutes=5)).timestamp()), "o": 1262.0, "h": 1266.0, "l": 1259.0, "c": 1261.0, "v": 90000},
            {"t": int((base_utc + timedelta(minutes=10)).timestamp()), "o": 1261.0, "h": 1264.0, "l": 1258.0, "c": 1260.0, "v": 95000},
            {"t": int((base_utc + timedelta(minutes=15)).timestamp()), "o": 1260.0, "h": 1261.0, "l": 1252.0, "c": 1254.0, "v": 160000},
        ]
        now_entry = datetime(2026, 12, 16, 4, 5, tzinfo=timezone.utc)
        # Low RVOL blocked
        q_low = {"symbol": "RELIANCE.NS", "ltp": 1254.0, "series": "EQ", "ts_utc": now_entry, "rvol": 0.9}
        res_blk = evaluate_and_execute_orb("RELIANCE.NS", bars, q_low, cfg, broker, {}, now_entry)
        self.assertEqual(res_blk["status"], "BLOCK")
        self.assertIn("RVOL", res_blk["reason"])

        # High RVOL triggers SELL MIS ORB
        q_hi = {"symbol": "RELIANCE.NS", "ltp": 1254.0, "series": "EQ", "ts_utc": now_entry, "rvol": 1.8}
        res_ok = evaluate_and_execute_orb("RELIANCE.NS", bars, q_hi, cfg, broker, {}, now_entry)
        self.assertEqual(res_ok["status"], "PASS")
        self.assertEqual(res_ok["order"]["side"], "SELL")


if __name__ == "__main__":
    unittest.main()
