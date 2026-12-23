"""QA Automation Engineer stress & boundary test suite (isolation, failure modes, edge cases)."""

import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from adapters.paper_broker import BrokerError, PaperBroker
from core.config import load_config
from core.notifier import notify_trade_event
from core.state import DailyState
from engine.orb_runner import evaluate_and_execute_orb
from engine.paper_loop import run_paper_loop
from web.dashboard import make_handler


class TestQAStressAndEdgeCases(unittest.TestCase):
    def _bars_buy(self, t0: int, base: float = 100.0, step: float = 1.0) -> list:
        return [
            {"t": t0, "o": base, "h": base + 2 * step, "l": base - 1 * step, "c": base + 1 * step, "v": 1000},
            {"t": t0 + 300, "o": base + 1 * step, "h": base + 3 * step, "l": base, "c": base + 2 * step, "v": 1000},
            {"t": t0 + 600, "o": base + 2 * step, "h": base + 4 * step, "l": base + 1 * step, "c": base + 3 * step, "v": 1000},
            {"t": t0 + 900, "o": base + 3 * step, "h": base + 6 * step, "l": base + 2 * step, "c": base + 5 * step, "v": 2000},
        ]

    def test_cash_exhaustion_blocks_cleanly_and_multi_position_flatten(self) -> None:
        """Two open positions exhausting cash must BLOCK 3rd trade cleanly, and flat_by closes per symbol."""
        cfg = load_config()
        cfg["max_order_inr"] = 25000
        t0 = int(datetime(2026, 12, 18, 3, 45, tzinfo=timezone.utc).timestamp())
        now_entry = datetime(2026, 12, 18, 4, 30, tzinfo=timezone.utc)  # 10:00 IST
        broker = PaperBroker(initial_cash=50000.0)
        with tempfile.TemporaryDirectory() as tmp:
            ds = DailyState(state_dir=tmp, date_str="2026-12-18")

            # Trade 1 & 2 deploy ~24,000 each -> remaining cash ~2,000
            for sym in ("RELIANCE.NS", "TCS.NS"):
                bars = self._bars_buy(t0, base=1000.0, step=4.0)
                q = {"ltp": 1020.0, "ts_utc": int(now_entry.timestamp()), "series": "EQ", "rvol": 2.0}
                res = evaluate_and_execute_orb(sym, bars, q, cfg, broker, ds.data["positions"], now_entry, daily_state=ds)
                self.assertEqual(res["status"], "PASS", res)

            # Verify no double-counting in DailyState vs PaperBroker
            ok_rec, diffs = broker.reconcile(ds.data["positions"])
            self.assertTrue(ok_rec, f"Reconciliation mismatch: {diffs}")

            # Trade 3 exceeds remaining cash -> must BLOCK, never raise BrokerError
            bars3 = self._bars_buy(t0, base=1000.0, step=4.0)
            q3 = {"ltp": 1020.0, "ts_utc": int(now_entry.timestamp()), "series": "EQ", "rvol": 2.0}
            res3 = evaluate_and_execute_orb("INFY.NS", bars3, q3, cfg, broker, ds.data["positions"], now_entry, daily_state=ds)
            self.assertEqual(res3["status"], "BLOCK")
            self.assertIn("insufficient cash", res3["reason"])

            # At 15:15 IST, flattening RELIANCE.NS must succeed even while TCS.NS is still open
            now_flat = datetime(2026, 12, 18, 9, 46, tzinfo=timezone.utc)  # 15:16 IST
            f1 = evaluate_and_execute_orb(
                "RELIANCE.NS", bars3, {"ltp": 1010.0, "ts_utc": int(now_flat.timestamp())},
                cfg, broker, ds.data["positions"], now_flat, daily_state=ds,
            )
            self.assertEqual(f1["status"], "FLATTENED")
            self.assertIn("TCS.NS", broker.positions)
            self.assertNotIn("RELIANCE.NS", broker.positions)

    def test_short_be2_and_trailing_stop_profit(self) -> None:
        """SELL position arms BE2 at -1R and trails downward with trail_r=0.5."""
        broker = PaperBroker(initial_cash=50000.0)
        broker.submit_bracket_order(
            "cid-short-trail", "SBIN.NS", qty=10, entry_price=500.0, stop=510.0, target=470.0,
            side="SELL", be2_enabled=True, trail_r=0.5,
        )
        # Drop to 480 (-2R): BE2 arms (500) and trail_r=0.5*10=5 moves stop to 485
        ex1 = broker.check_exits({"SBIN.NS": 480.0})
        self.assertEqual(ex1, [])
        self.assertTrue(broker.positions["SBIN.NS"]["be2_armed"])
        self.assertEqual(broker.positions["SBIN.NS"]["stop"], 485.0)

        # Bounce to 486 exits profitably at trailed stop
        ex2 = broker.check_exits({"SBIN.NS": 486.0})
        self.assertEqual(len(ex2), 1)
        self.assertEqual(ex2[0]["reason"], "EXIT_STOP")
        self.assertGreater(ex2[0]["pnl"], 0.0)

    def test_notifier_failure_never_breaks_order_execution(self) -> None:
        """Network/HTTP errors in notifier must be swallowed safely without aborting trades."""
        env = {"TELEGRAM_BOT_TOKEN": "bad", "TELEGRAM_CHAT_ID": "1", "NTFY_TOPIC": "t", "NOTIFY_WEBHOOK_URL": "http://bad"}
        with patch.dict(os.environ, env, clear=False), patch("urllib.request.urlopen", side_effect=TimeoutError("net down")):
            sent = notify_trade_event("ORDER_FILL", {"symbol": "TCS.NS", "side": "BUY", "fill_qty": 1, "entry_price": 100})
            self.assertEqual(sent, [])

            broker = PaperBroker(initial_cash=50000.0)
            order = broker.submit_bracket_order("cid-net-err", "TCS.NS", qty=5, entry_price=100.0, stop=95.0, target=110.0)
            self.assertEqual(order["status"], "filled")
            closed = broker.close_symbol("TCS.NS", 110.0, reason="EXIT_TARGET")
            self.assertEqual(closed["pnl"], 50.0)

    def test_boundary_inputs_and_rvol_threshold(self) -> None:
        """Boundary RVOL (1.499 vs 1.500), empty bars, and zero qty must behave safely."""
        cfg = load_config()
        cfg["max_order_inr"] = 25000
        t0 = int(datetime(2026, 12, 18, 3, 45, tzinfo=timezone.utc).timestamp())
        now_entry = datetime(2026, 12, 18, 4, 30, tzinfo=timezone.utc)
        bars = self._bars_buy(t0, base=100.0)
        broker = PaperBroker(initial_cash=50000.0)

        # RVOL 1.499 blocked
        res_low = evaluate_and_execute_orb(
            "AXISBANK.NS", bars, {"ltp": 105.0, "ts_utc": int(now_entry.timestamp()), "series": "EQ", "rvol": 1.499},
            cfg, broker, {}, now_entry,
        )
        self.assertEqual(res_low["status"], "BLOCK")

        # Empty bars returns WAITING, never IndexError
        res_empty = evaluate_and_execute_orb(
            "AXISBANK.NS", [], {"ltp": 105.0, "ts_utc": int(now_entry.timestamp()), "series": "EQ", "rvol": 2.0},
            cfg, broker, {}, now_entry,
        )
        self.assertEqual(res_empty["status"], "WAITING")

        with self.assertRaises(BrokerError):
            broker.submit_bracket_order("bad-qty", "AXISBANK.NS", qty=0, entry_price=100.0, stop=95.0, target=110.0)

    def test_paper_loop_isolates_bad_symbol_and_flattens_at_1515(self) -> None:
        """One failing symbol feed must not stop other symbols or 15:15 IST flatten."""
        cfg = load_config()
        cfg["max_order_inr"] = 25000
        t0 = int(datetime(2026, 12, 18, 3, 45, tzinfo=timezone.utc).timestamp())
        times = [
            datetime(2026, 12, 18, 4, 30, tzinfo=timezone.utc),  # 10:00 IST
            datetime(2026, 12, 18, 9, 46, tzinfo=timezone.utc),  # 15:16 IST
        ]
        idx = {"i": 0}

        def now_fn() -> datetime:
            return times[min(idx["i"], len(times) - 1)]

        def sleep_fn(_sec: float) -> None:
            idx["i"] += 1

        def fetch_fn(sym: str, now_utc: datetime):
            if sym == "BAD.NS":
                raise RuntimeError("simulated feed timeout")
            return self._bars_buy(t0, base=100.0), {"ltp": 105.0, "ts_utc": int(now_utc.timestamp()), "series": "EQ", "rvol": 2.0}

        with tempfile.TemporaryDirectory() as tmp:
            ds = DailyState(state_dir=tmp, date_str="2026-12-18")
            broker = PaperBroker(initial_cash=50000.0)
            events = run_paper_loop(
                ["BAD.NS", "SBIN.NS"], cfg, fetch_fn, broker, ds,
                now_fn=now_fn, sleep_fn=sleep_fn, poll_seconds=0.0, max_iterations=3,
            )
            self.assertEqual(broker.positions, {})
            self.assertTrue(any(e.get("decision") == "ERROR" and e.get("symbol") == "BAD.NS" for e in events))
            self.assertTrue(any(e.get("event") == "FLATTENED" for e in events))

    def test_corrupt_state_recovery_and_concurrent_save(self) -> None:
        """Corrupt DailyState JSON must recover cleanly, and concurrent save() must not collide."""
        import threading
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "daily-2026-12-18.json")
            with open(p, "w", encoding="utf-8") as f:
                f.write("{broken json")
            ds = DailyState(state_dir=tmp, date_str="2026-12-18")
            self.assertEqual(ds.data["trades_today"], 0)
            errs = []

            def _save():
                for _ in range(15):
                    try:
                        ds.save()
                    except Exception as exc:
                        errs.append(exc)

            threads = [threading.Thread(target=_save) for _ in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errs, [])

    def test_dashboard_rejects_bad_json_and_xss_symbol(self) -> None:
        """POST /api/dryrun must return HTTP 400 on malformed JSON or XSS/invalid symbol."""
        import json
        import threading
        import urllib.error
        import urllib.request
        from http.server import ThreadingHTTPServer

        handler = make_handler(fetch_fn=lambda s: ([], {"ltp": 100.0, "ts_utc": 0}))
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            for payload in (b"{bad json", json.dumps({"symbol": "<script>alert(1)</script>"}).encode()):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/dryrun",
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req, timeout=5)
                self.assertEqual(ctx.exception.code, 400)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
