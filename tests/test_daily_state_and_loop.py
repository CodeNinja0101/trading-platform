import os
import shutil
import unittest
from datetime import datetime, timedelta, timezone

from adapters.paper_broker import PaperBroker
from core.audit import AuditLogger
from core.config import load_config
from core.state import DailyState
from engine.cloud_runner import run_cli
from engine.paper_loop import run_paper_loop


class TestDailyStateAndPaperLoop(unittest.TestCase):
    def setUp(self):
        self.state_dir = "state_test"
        self.log_dir = "logs_test_loop"
        for d in (self.state_dir, self.log_dir):
            if os.path.exists(d):
                shutil.rmtree(d)

    def tearDown(self):
        for d in (self.state_dir, self.log_dir):
            if os.path.exists(d):
                shutil.rmtree(d)

    def test_daily_loss_and_trade_count_caps(self):
        ds = DailyState(state_dir=self.state_dir, date_str="2026-12-16")
        self.assertTrue(ds.can_take_trade(500.0, max_trades=3, max_daily_loss_inr=1500.0)[0])
        ds.record_entry("RELIANCE.NS", 10, 500.0)
        ds.record_entry("TCS.NS", 5, 500.0)
        # 1000 open risk + 600 new risk = 1600 > 1500 -> blocked
        ok, why = ds.can_take_trade(600.0, max_trades=3, max_daily_loss_inr=1500.0)
        self.assertFalse(ok)
        self.assertIn("daily loss cap", why)

        # Reload from disk to verify persistence
        ds2 = DailyState(state_dir=self.state_dir, date_str="2026-12-16")
        self.assertEqual(ds2.data["trades_today"], 2)
        self.assertEqual(ds2.data["open_risk_inr"], 1000.0)

    def test_paper_loop_enters_and_flattens_at_1515(self):
        cfg = load_config("config/small_step.json")
        audit = AuditLogger(log_dir=self.log_dir)
        ds = DailyState(state_dir=self.state_dir, date_str="2026-12-16")
        broker = PaperBroker(initial_cash=cfg["budget"], audit=audit)

        base_utc = datetime(2026, 12, 16, 3, 45, tzinfo=timezone.utc)  # 09:15 IST
        bars = [
            {"t": int((base_utc + timedelta(minutes=0)).timestamp()), "o": 1260.0, "h": 1265.0, "l": 1258.0, "c": 1262.0, "v": 100000},
            {"t": int((base_utc + timedelta(minutes=5)).timestamp()), "o": 1262.0, "h": 1266.0, "l": 1260.0, "c": 1264.0, "v": 90000},
            {"t": int((base_utc + timedelta(minutes=10)).timestamp()), "o": 1264.0, "h": 1268.0, "l": 1261.0, "c": 1265.0, "v": 95000},
            {"t": int((base_utc + timedelta(minutes=15)).timestamp()), "o": 1265.0, "h": 1274.0, "l": 1264.0, "c": 1272.0, "v": 150000},
        ]

        # Simulated clock: 09:35 IST (entry), then 15:15 IST (auto-flatten)
        ticks = [
            datetime(2026, 12, 16, 4, 5, tzinfo=timezone.utc),
            datetime(2026, 12, 16, 9, 45, tzinfo=timezone.utc),
        ]
        idx = {"i": 0}

        def now_fn():
            t = ticks[min(idx["i"], len(ticks) - 1)]
            idx["i"] += 1
            return t

        def fetch_fn(sym, now_utc):
            ltp = 1272.0 if now_utc < ticks[1] else 1280.0
            return bars, {"symbol": sym, "ltp": ltp, "series": "EQ", "ts_utc": now_utc}

        events = run_paper_loop(
            ["RELIANCE.NS"],
            cfg,
            fetch_fn,
            broker,
            ds,
            audit=audit,
            now_fn=now_fn,
            sleep_fn=lambda _: None,
            poll_seconds=0.0,
            max_iterations=5,
        )
        self.assertEqual(events[0]["status"], "PASS")
        self.assertEqual(events[-1]["event"], "FLATTENED")
        self.assertEqual(broker.positions, {})
        self.assertGreater(ds.data["realized_pnl"], 0)

    def test_paper_loop_auto_exits_on_target_hit(self):
        cfg = load_config("config/small_step.json")
        audit = AuditLogger(log_dir=self.log_dir)
        ds = DailyState(state_dir=self.state_dir, date_str="2026-12-16")
        broker = PaperBroker(initial_cash=cfg["budget"], audit=audit)

        base_utc = datetime(2026, 12, 16, 3, 45, tzinfo=timezone.utc)
        bars = [
            {"t": int((base_utc + timedelta(minutes=0)).timestamp()), "o": 1260.0, "h": 1265.0, "l": 1258.0, "c": 1262.0, "v": 100000},
            {"t": int((base_utc + timedelta(minutes=5)).timestamp()), "o": 1262.0, "h": 1266.0, "l": 1260.0, "c": 1264.0, "v": 90000},
            {"t": int((base_utc + timedelta(minutes=10)).timestamp()), "o": 1264.0, "h": 1268.0, "l": 1261.0, "c": 1265.0, "v": 95000},
            {"t": int((base_utc + timedelta(minutes=15)).timestamp()), "o": 1265.0, "h": 1274.0, "l": 1264.0, "c": 1272.0, "v": 150000},
        ]

        ticks = [
            datetime(2026, 12, 16, 4, 5, tzinfo=timezone.utc),   # 09:35 IST: enter @ 1272, target ~ 1290
            datetime(2026, 12, 16, 4, 25, tzinfo=timezone.utc),  # 09:55 IST: ltp=1295 -> EXIT_TARGET
            datetime(2026, 12, 16, 9, 45, tzinfo=timezone.utc),  # 15:15 IST: loop ends
        ]
        idx = {"i": 0}

        def now_fn():
            t = ticks[min(idx["i"], len(ticks) - 1)]
            idx["i"] += 1
            return t

        def fetch_fn(sym, now_utc):
            ltp = 1272.0 if now_utc == ticks[0] else 1295.0
            return bars, {"symbol": sym, "ltp": ltp, "series": "EQ", "ts_utc": now_utc}

        events = run_paper_loop(
            ["RELIANCE.NS"], cfg, fetch_fn, broker, ds, audit=audit,
            now_fn=now_fn, sleep_fn=lambda _: None, poll_seconds=0.0, max_iterations=5,
        )
        self.assertTrue(any(e.get("decision") == "ENTER" for e in events))
        self.assertTrue(any(e.get("decision") == "EXIT_TARGET" for e in events))
        self.assertEqual(broker.positions, {})
        self.assertGreater(ds.data["realized_pnl"], 0)

    def test_cloud_runner_once_offline(self):
        base_utc = datetime(2026, 12, 16, 3, 45, tzinfo=timezone.utc)
        bars = [
            {"t": int((base_utc + timedelta(minutes=0)).timestamp()), "o": 1260.0, "h": 1265.0, "l": 1258.0, "c": 1262.0, "v": 100000},
            {"t": int((base_utc + timedelta(minutes=5)).timestamp()), "o": 1262.0, "h": 1266.0, "l": 1260.0, "c": 1264.0, "v": 90000},
        ]

        def fake_fetch(sym, now_utc):
            return bars, {"symbol": sym, "ltp": 1264.0, "series": "EQ", "ts_utc": now_utc}

        code = run_cli(["RELIANCE.NS"], "config/small_step.json", self.state_dir, self.log_dir, once=True, fetch_fn=fake_fetch)
        self.assertEqual(code, 0)

    def test_paper_loop_survives_transient_fetch_error(self):
        cfg = load_config("config/small_step.json")
        audit = AuditLogger(log_dir=self.log_dir)
        ds = DailyState(state_dir=self.state_dir, date_str="2026-12-16")
        broker = PaperBroker(initial_cash=cfg["budget"], audit=audit)
        now_utc = datetime(2026, 12, 16, 4, 5, tzinfo=timezone.utc)

        def flaky_fetch(sym, _now):
            if sym == "RELIANCE.NS":
                raise RuntimeError("HTTP 429 simulated")
            return [], {"symbol": sym, "ltp": 1000.0, "series": "EQ", "ts_utc": now_utc}

        events = run_paper_loop(
            ["RELIANCE.NS", "TCS.NS"], cfg, flaky_fetch, broker, ds, audit=audit,
            now_fn=lambda: now_utc, sleep_fn=lambda _: None, poll_seconds=0.0, max_iterations=1,
        )
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["status"], "ERROR")
        self.assertEqual(events[1]["status"], "WAITING")


if __name__ == "__main__":
    unittest.main()
