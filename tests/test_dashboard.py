import json
import os
import shutil
import threading
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import HTTPServer

from web.dashboard import make_handler


class TestDashboard(unittest.TestCase):
    def setUp(self):
        self.state_dir = "state_test_web"
        self.log_dir = "logs_test_web"
        for d in (self.state_dir, self.log_dir):
            if os.path.exists(d):
                shutil.rmtree(d)

    def tearDown(self):
        for d in (self.state_dir, self.log_dir):
            if os.path.exists(d):
                shutil.rmtree(d)

    def test_status_and_dryrun_endpoints(self):
        base_utc = datetime(2026, 12, 16, 3, 45, tzinfo=timezone.utc)
        bars = [
            {"t": int((base_utc + timedelta(minutes=0)).timestamp()), "o": 1260.0, "h": 1265.0, "l": 1258.0, "c": 1262.0, "v": 100000},
            {"t": int((base_utc + timedelta(minutes=5)).timestamp()), "o": 1262.0, "h": 1266.0, "l": 1260.0, "c": 1264.0, "v": 90000},
            {"t": int((base_utc + timedelta(minutes=10)).timestamp()), "o": 1264.0, "h": 1268.0, "l": 1261.0, "c": 1265.0, "v": 95000},
        ]

        def fake_fetch(sym):
            return bars, {"symbol": sym, "ltp": 1265.0, "series": "EQ", "ts_utc": datetime.now(timezone.utc)}

        def fake_market():
            return {"nifty50": {"price": 25719.25, "change_pct": -0.7}, "india_vix": {"price": 14.64, "change_pct": 2.73}}

        handler = make_handler("config/small_step.json", self.state_dir, self.log_dir, fetch_fn=fake_fetch, market_fn=fake_market)
        srv = HTTPServer(("127.0.0.1", 0), handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status") as r:
                st = json.loads(r.read().decode("utf-8"))
            self.assertEqual(st["mode"], "PAPER")
            self.assertEqual(st["config"]["budget"], 50000)

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/market") as r:
                mk = json.loads(r.read().decode("utf-8"))
            self.assertEqual(mk["nifty50"]["price"], 25719.25)
            self.assertEqual(mk["india_vix"]["price"], 14.64)

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/dryrun",
                data=json.dumps({"symbol": "RELIANCE.NS"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req) as r:
                dr = json.loads(r.read().decode("utf-8"))
            self.assertIn(dr["status"], ("WAITING", "BLOCK", "PASS", "FLATTENED"))

            # Start & stop background paper loop via API
            req_start = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/loop/start",
                data=json.dumps({"symbols": "RELIANCE.NS, LT.NS", "poll_seconds": 0.1}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_start) as r:
                st_start = json.loads(r.read().decode("utf-8"))
            self.assertTrue(st_start["running"])
            self.assertEqual(st_start["symbols"], ["RELIANCE.NS", "LT.NS"])

            req_stop = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/loop/stop",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_stop) as r:
                st_stop = json.loads(r.read().decode("utf-8"))
            self.assertFalse(st_stop["running"])

            # Place paper test trade & flatten via API
            req_buy = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/paper/buy",
                data=json.dumps({"symbol": "RELIANCE.NS"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_buy) as r:
                buy_res = json.loads(r.read().decode("utf-8"))
            self.assertEqual(buy_res["status"], "PASS")

            req_flat = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/paper/flatten",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_flat) as r:
                flat_res = json.loads(r.read().decode("utf-8"))
            self.assertEqual(flat_res["status"], "FLATTENED")
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
