"""Unit tests for zero-dependency trade execution notifier."""

import io
import os
import unittest
from unittest.mock import patch

from core.notifier import format_trade_message, notify_trade_event


class _DummyResp:
    def read(self) -> bytes:
        return b'{"ok": true}'


class TestNotifier(unittest.TestCase):
    def test_format_order_and_exit_messages(self) -> None:
        m1 = format_trade_message(
            "ORDER_FILL",
            {"symbol": "LT.NS", "side": "BUY", "fill_qty": 5, "entry_price": 4333.9, "stop": 4305.25, "target": 4391.2},
        )
        self.assertIn("[PAPER BUY] LT.NS x5", m1)
        m2 = format_trade_message(
            "EXIT_TARGET",
            {"symbol": "LT.NS", "qty": 5, "avg_price": 4333.9, "exit_price": 4391.2, "net_pnl": 261.5},
        )
        self.assertIn("+₹261.5", m2)

    def test_notify_channels_and_disable_flag(self) -> None:
        env = {
            "TELEGRAM_BOT_TOKEN": "123:abc",
            "TELEGRAM_CHAT_ID": "999",
            "NTFY_TOPIC": "nse-test-topic",
            "NOTIFY_WEBHOOK_URL": "https://example.com/hook",
        }
        with patch.dict(os.environ, env, clear=False), patch("urllib.request.urlopen", return_value=_DummyResp()) as mock_open:
            sent = notify_trade_event("ORDER_FILL", {"symbol": "TCS.NS", "side": "SELL", "fill_qty": 3, "entry_price": 2500, "stop": 2520, "target": 2460})
            self.assertEqual(sent, ["telegram", "ntfy", "webhook"])
            self.assertEqual(mock_open.call_count, 3)

        with patch.dict(os.environ, {**env, "DISABLE_NOTIFICATIONS": "1"}, clear=False), patch("urllib.request.urlopen") as mock_open:
            sent2 = notify_trade_event("EXIT_STOP", {"symbol": "TCS.NS", "qty": 3, "avg_price": 2500, "exit_price": 2520, "net_pnl": -70})
            self.assertEqual(sent2, [])
            mock_open.assert_not_called()


if __name__ == "__main__":
    unittest.main()
