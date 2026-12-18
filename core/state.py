"""Persistent daily trading state (trades count, realized/open risk, and position tracking) keyed by IST date."""

import json
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

IST_OFFSET = timedelta(hours=5, minutes=30)


def ist_date_str(now_utc: Optional[datetime] = None) -> str:
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)
    elif now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    return (now_utc + IST_OFFSET).date().isoformat()


class DailyState:
    """Persists per-day trade count, realized loss, open risk, and local positions."""

    def __init__(self, state_dir: str = "state", date_str: Optional[str] = None):
        self.state_dir = state_dir
        self.date_str = date_str or ist_date_str()
        self.path = os.path.join(self.state_dir, f"daily-{self.date_str}.json")
        self._lock = threading.Lock()
        self.data: Dict[str, Any] = self._load()

    def _load(self) -> Dict[str, Any]:
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    doc = json.load(f)
                if isinstance(doc, dict) and doc.get("date") == self.date_str:
                    return doc
            except (json.JSONDecodeError, ValueError, OSError):
                pass
        return {
            "date": self.date_str,
            "trades_today": 0,
            "realized_pnl": 0.0,
            "open_risk_inr": 0.0,
            "positions": {},
        }

    def save(self) -> None:
        with self._lock:
            os.makedirs(self.state_dir, exist_ok=True)
            tmp = f"{self.path}.{threading.get_ident()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
                f.write("\n")
            os.replace(tmp, self.path)

    def can_take_trade(self, new_trade_risk_inr: float, max_trades: int, max_daily_loss_inr: float) -> tuple[bool, str]:
        if self.data["trades_today"] >= max_trades:
            return False, f"max_trades_per_day reached ({self.data['trades_today']}/{max_trades})"
        loss_so_far = max(0.0, -float(self.data["realized_pnl"]))
        projected_loss = loss_so_far + float(self.data["open_risk_inr"]) + float(new_trade_risk_inr)
        if projected_loss > float(max_daily_loss_inr) + 1e-6:
            return (
                False,
                f"daily loss cap exceeded: projected ₹{projected_loss:.2f} > limit ₹{max_daily_loss_inr:.2f}",
            )
        return True, "OK"

    def record_entry(self, symbol: str, qty: int, trade_risk_inr: float) -> None:
        self.data["trades_today"] += 1
        self.data["open_risk_inr"] = round(float(self.data["open_risk_inr"]) + float(trade_risk_inr), 2)
        pos = self.data["positions"]
        pos[symbol] = int(pos.get(symbol, 0)) + int(qty)
        self.save()

    def record_flatten(self, closed_records: list[Dict[str, Any]]) -> None:
        details = self.data.get("position_details") or {}
        for rec in closed_records:
            sym = rec["symbol"]
            self.data["realized_pnl"] = round(float(self.data["realized_pnl"]) + float(rec["pnl"]), 2)
            net_p = rec.get("net_pnl", rec["pnl"])
            self.data["net_realized_pnl"] = round(float(self.data.get("net_realized_pnl", 0.0)) + float(net_p), 2)
            self.data["positions"].pop(sym, None)
            details.pop(sym, None)
        if not self.data["positions"]:
            self.data["open_risk_inr"] = 0.0
        self.save()
