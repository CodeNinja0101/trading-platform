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
            with open(f"{tmp}/daily-2026-12-21.json", "r", encoding="utf-8") as f:
                ds = json.load(f)
            self.assertEqual(ds["trades_today"], 1)
            self.assertEqual(list(ds["positions"].keys()), ["HIGHVOL.NS"])


if __name__ == "__main__":
    unittest.main()
