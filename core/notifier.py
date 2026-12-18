"""Zero-dependency trade execution notifier (Telegram, ntfy.sh, Discord/Slack webhook)."""

import json
import os
import urllib.request
from typing import Any, Dict, List


def format_trade_message(event: str, payload: Dict[str, Any]) -> str:
    """Format a concise human-readable trade execution alert."""
    sym = payload.get("symbol", "UNKNOWN")
    if event == "ORDER_FILL":
        side = payload.get("side", "BUY")
        qty = payload.get("fill_qty", payload.get("qty", 0))
        entry = payload.get("entry_price", 0.0)
        stop = payload.get("stop", 0.0)
        target = payload.get("target", 0.0)
        return (
            f"[PAPER {side}] {sym} x{qty} @ ₹{entry}\n"
            f"Stop: ₹{stop} | Target: ₹{target}"
        )
    qty = payload.get("qty", 0)
    avg = payload.get("avg_price", 0.0)
    ex = payload.get("exit_price", 0.0)
    net = payload.get("net_pnl", payload.get("pnl", 0.0))
    sign = "+" if float(net) >= 0 else ""
    return (
        f"[{event}] {sym} x{qty}\n"
        f"Entry: ₹{avg} -> Exit: ₹{ex} | Net PnL: {sign}₹{net}"
    )


def notify_trade_event(event: str, payload: Dict[str, Any], timeout: int = 5) -> List[str]:
    """Send non-blocking trade alerts to configured channels; never raises into trading loop."""
    if os.environ.get("DISABLE_NOTIFICATIONS", "").lower() in ("1", "true", "yes"):
        return []

    msg = format_trade_message(event, payload)
    sent: List[str] = []

    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if tg_token and tg_chat:
        try:
            url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
            body = json.dumps({"chat_id": tg_chat, "text": msg}).encode("utf-8")
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            urllib.request.urlopen(req, timeout=timeout).read()
            sent.append("telegram")
        except Exception:
            pass

    ntfy_topic = os.environ.get("NTFY_TOPIC", "").strip()
    if ntfy_topic:
        try:
            url = ntfy_topic if ntfy_topic.startswith("http") else f"https://ntfy.sh/{ntfy_topic}"
            req = urllib.request.Request(
                url,
                data=msg.encode("utf-8"),
                headers={"Title": f"NSE Paper Bot: {event}", "Content-Type": "text/plain"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=timeout).read()
            sent.append("ntfy")
        except Exception:
            pass

    webhook = os.environ.get("NOTIFY_WEBHOOK_URL", "").strip()
    if webhook:
        try:
            body = json.dumps({"content": msg, "text": msg}).encode("utf-8")
            req = urllib.request.Request(webhook, data=body, headers={"Content-Type": "application/json"}, method="POST")
            urllib.request.urlopen(req, timeout=timeout).read()
            sent.append("webhook")
        except Exception:
            pass

    return sent
