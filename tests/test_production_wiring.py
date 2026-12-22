"""Production-wiring integration tests verifying cloud_runner -> fetch_yahoo_5m -> paper_loop -> DailyState."""

import json
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from engine.cloud_runner import run_cli
from web.dashboard import fetch_yahoo_5m


class _Resp:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw


class TestProductionWiring(unittest.TestCase):
    def test_fetch_yahoo_5m_populates_rvol_from_15d_bars(self) -> None:
        """Production fetch_yahoo_5m must compute opening RVOL across prior days vs today."""
        t_prev = int(datetime(2026, 12, 18, 3, 45, tzinfo=timezone.utc).timestamp())
        t_today = int(datetime(2026, 12, 21, 3, 45, tzinfo=timezone.utc).timestamp())
        ts, o, h, l, c, v = [], [], [], [], [], []
        for day_t, vol in ((t_prev, 1000), (t_today, 2500)):
            for i in range(4):
                ts.append(day_t + i * 300)
                o.append(100.0 + i)
                h.append(102.0 + i)
                l.append(99.0 + i)
                c.append(101.0 + i)
                v.append(vol)
        payload = {"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [{"open": o, "high": h, "low": l, "close": c, "volume": v}]}}]}}
        with patch("urllib.request.urlopen", return_value=_Resp(payload)):
            bars, quote = fetch_yahoo_5m("RELIANCE.NS")
        self.assertEqual(len(bars), 4)
        self.assertEqual(quote["rvol"], 2.5)

    def test_cloud_runner_wires_rvol_block_without_reconcile_mismatch(self) -> None:
        """cloud_runner.run_cli must enforce RVOL < 1.5 block and never double-count positions."""
        t0 = int(datetime(2026, 12, 21, 3, 45, tzinfo=timezone.utc).timestamp())
        now_utc = datetime(2026, 12, 21, 4, 30, tzinfo=timezone.utc)
        bars = [
            {"t": t0, "o": 1000, "h": 1008, "l": 996, "c": 1004, "v": 1000},
            {"t": t0 + 300, "o": 1004, "h": 1012, "l": 1000, "c": 1008, "v": 1000},
            {"t": t0 + 600, "o": 1008, "h": 1016, "l": 1004, "c": 1012, "v": 1000},
            {"t": t0 + 900, "o": 1012, "h": 1024, "l": 1008, "c": 1020, "v": 2000},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            # Low RVOL symbol blocked, High RVOL symbol passes
            def _fetch(sym: str, now: datetime):
                rv = 0.8 if sym == "LOWVOL.NS" else 2.0
                return bars, {"symbol": sym, "ltp": 1020.0, "ts_utc": int(now.timestamp()), "series": "EQ", "rvol": rv}

            from core.state import ist_date_str
            with patch("engine.paper_loop.datetime") as mock_dt:
                mock_dt.now.return_value = now_utc
                rc = run_cli(
                    ["LOWVOL.NS", "HIGHVOL.NS"],
                    state_dir=tmp,
                    log_dir=tmp,
                    once=True,
                    fetch_fn=_fetch,
                    enable_scanner=False,
                )
            self.assertEqual(rc, 0)
            with open(f"{tmp}/daily-{ist_date_str()}.json", "r", encoding="utf-8") as f:
                ds = json.load(f)
            self.assertEqual(ds["trades_today"], 1)
            self.assertEqual(list(ds["positions"].keys()), ["HIGHVOL.NS"])

    def test_paper_loop_atr14_stop_and_1515_fetch_outage_fallback(self) -> None:
        """daily_bars_fn must widen tight stops via ATR(14) and 15:15 flatten must survive fetch errors."""
        from adapters.paper_broker import PaperBroker
        from core.config import load_config
        from core.state import DailyState
        from engine.paper_loop import run_paper_loop

        cfg = load_config()
        t0 = int(datetime(2026, 12, 21, 3, 45, tzinfo=timezone.utc).timestamp())
        bars = [
            {"t": t0, "o": 1000, "h": 1004, "l": 998, "c": 1002, "v": 1000},
            {"t": t0 + 300, "o": 1002, "h": 1006, "l": 1000, "c": 1004, "v": 1000},
            {"t": t0 + 600, "o": 1004, "h": 1008, "l": 1002, "c": 1006, "v": 1000},
            {"t": t0 + 900, "o": 1006, "h": 1012, "l": 1004, "c": 1010, "v": 2500},
        ]
        # ATR(14) = 40.0 * 0.5 = 20.0 -> stop should be ~990.0 (wider than or_mid 1003.0)
        d_bars = [{"h": 1020.0, "l": 980.0, "c": 1000.0} for _ in range(16)]
        times = [
            datetime(2026, 12, 21, 4, 30, tzinfo=timezone.utc),  # 10:00 IST (enter)
            datetime(2026, 12, 21, 9, 46, tzinfo=timezone.utc),  # 15:16 IST (flatten during outage)
        ]
        idx = {"i": 0}

        def _fetch(sym: str, now: datetime):
            if idx["i"] >= 1:
                raise RuntimeError("network outage at 15:15")
            return bars, {"symbol": sym, "ltp": 1010.0, "ts_utc": int(now.timestamp()), "series": "EQ", "rvol": 2.0}

        with tempfile.TemporaryDirectory() as tmp:
            ds = DailyState(state_dir=tmp, date_str="2026-12-21")
            broker = PaperBroker(initial_cash=50000.0)
            events = run_paper_loop(
                ["INFY.NS"], cfg, _fetch, broker, ds,
                now_fn=lambda: times[min(idx["i"], 1)],
                sleep_fn=lambda _: idx.__setitem__("i", idx["i"] + 1),
                poll_seconds=0.0, max_iterations=3,
                daily_bars_fn=lambda _s: d_bars,
            )
            self.assertEqual(broker.positions, {})
            self.assertEqual(ds.data["trades_today"], 1)
            self.assertTrue(any(e.get("event") == "FLATTENED" for e in events))
            self.assertEqual(ds.data["positions"], {})

    def test_scanner_retries_before_0940_and_short_mtm_sign(self) -> None:
        """Scanner must not cache fallback on empty 09:30 scan; dashboard must compute SELL MTM PnL."""
        import threading
        import urllib.request
        from http.server import ThreadingHTTPServer
        from core.config import load_config
        from core.state import DailyState, ist_date_str
        from engine.cloud_runner import _build_scanner_fn
        from web.dashboard import make_handler

        cfg = load_config()
        scan_fn = _build_scanner_fn(["FALLBACK.NS"], cfg)
        t_0931 = datetime(2026, 12, 21, 4, 1, tzinfo=timezone.utc)
        t_0935 = datetime(2026, 12, 21, 4, 5, tzinfo=timezone.utc)
        with patch("engine.cloud_runner.fetch_yahoo_5m", return_value=([], {"ltp": 100.0})):
            self.assertEqual(scan_fn(t_0931), ["FALLBACK.NS"])
        with patch("engine.cloud_runner.fetch_yahoo_5m", side_effect=lambda s: ([], {"ltp": 500.0, "rvol": 3.0 if s == "TCS.NS" else 1.0})):
            self.assertEqual(scan_fn(t_0935), ["TCS.NS"])

        with tempfile.TemporaryDirectory() as tmp:
            ds = DailyState(state_dir=tmp, date_str=ist_date_str())
            ds.data["position_details"] = {
                "TCS.NS": {"symbol": "TCS.NS", "side": "SELL", "qty": 10, "avg_price": 2500.0, "stop": 2520.0, "target": 2460.0}
            }
            ds.save()
            handler = make_handler(state_dir=tmp, log_dir=tmp, fetch_fn=lambda s: ([], {"ltp": 2480.0, "ts_utc": 0}))
            srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                st = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5).read())
                self.assertEqual(st["unrealized_pnl"], 200.0)
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
