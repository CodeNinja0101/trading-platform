"""Paper trading broker simulator with idempotency, partial fills, reconciliation, and 15:15 flatten."""

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from core.charges import calculate_intraday_charges
from core.notifier import notify_trade_event


class BrokerError(Exception):
    """Raised on invalid broker operations or insufficient funds."""


class PaperBroker:
    """In-memory paper broker enforcing idempotency, partial-fill SL sizing, and reconciliation."""

    def __init__(self, initial_cash: float, audit: Optional[Any] = None):
        self.cash = float(initial_cash)
        self.positions: Dict[str, Dict[str, Any]] = {}
        self.orders: Dict[str, Dict[str, Any]] = {}
        self.realized_pnl: float = 0.0
        self.audit = audit

    def submit_bracket_order(
        self,
        client_order_id: str,
        symbol: str,
        qty: int,
        entry_price: float,
        stop: float,
        target: float,
        fill_qty: Optional[int] = None,
        now_utc: Optional[datetime] = None,
        side: str = "BUY",
        be2_enabled: bool = False,
        trail_r: float = 0.0,
    ) -> Dict[str, Any]:
        """Submit an idempotent bracket order; supports partial fills with dynamic SL/target qty."""
        if client_order_id in self.orders:
            existing = dict(self.orders[client_order_id])
            existing["duplicate"] = True
            return existing

        if qty <= 0:
            raise BrokerError("qty must be > 0")
        filled = qty if fill_qty is None else int(fill_qty)
        if not (0 < filled <= qty):
            raise BrokerError(f"fill_qty ({filled}) must be between 1 and qty ({qty})")

        cost = round(filled * entry_price, 2)
        if cost > self.cash + 1e-6:
            raise BrokerError(f"Insufficient cash: need {cost:.2f}, have {self.cash:.2f}")

        s = side.strip().upper()
        if s not in ("BUY", "SELL"):
            raise BrokerError(f"Invalid side: {side}")
        self.cash = round(self.cash - cost, 2)
        prev = self.positions.get(symbol)
        if prev:
            total_qty = prev["qty"] + filled
            avg = round((prev["qty"] * prev["avg_price"] + cost) / total_qty, 4)
        else:
            total_qty = filled
            avg = entry_price

        risk_ps = round(abs(avg - stop), 4)
        self.positions[symbol] = {
            "symbol": symbol,
            "side": s,
            "qty": total_qty,
            "avg_price": avg,
            "stop": stop,
            "target": target,
            "initial_risk": risk_ps,
            "be2_enabled": bool(be2_enabled),
            "be2_armed": False,
            "trail_r": float(trail_r),
            "stop_qty": total_qty,
            "target_qty": total_qty,
        }

        order = {
            "client_order_id": client_order_id,
            "symbol": symbol,
            "side": s,
            "qty": qty,
            "fill_qty": filled,
            "stop_qty": total_qty,
            "target_qty": total_qty,
            "entry_price": entry_price,
            "stop": stop,
            "target": target,
            "status": "filled" if filled == qty else "partial",
            "duplicate": False,
        }
        self.orders[client_order_id] = order

        if self.audit:
            self.audit.log("ORDER_FILL", order, now_utc=now_utc)
        notify_trade_event("ORDER_FILL", order)
        return dict(order)

    def reconcile(self, local_positions: Dict[str, int]) -> Tuple[bool, List[str]]:
        """Compare local tracked positions against broker truth."""
        diffs: List[str] = []
        for sym, local_qty in local_positions.items():
            broker_qty = self.positions.get(sym, {}).get("qty", 0)
            if broker_qty != local_qty:
                diffs.append(f"{sym}: local={local_qty}, broker={broker_qty}")
        for sym, pos in self.positions.items():
            if sym not in local_positions and pos["qty"] != 0:
                diffs.append(f"{sym}: local=0, broker={pos['qty']}")
        return len(diffs) == 0, diffs

    def close_symbol(
        self,
        symbol: str,
        exit_price: float,
        reason: str = "FLATTEN",
        now_utc: Optional[datetime] = None,
    ) -> Optional[Dict[str, Any]]:
        """Close one open position at exit_price and update cash, realized_pnl, and audit."""
        pos = self.positions.pop(symbol, None)
        if not pos:
            return None
        qty = pos["qty"]
        avg_price = pos["avg_price"]
        side = pos.get("side", "BUY")
        if side == "SELL":
            pnl = round((avg_price - exit_price) * qty, 2)
            charges = calculate_intraday_charges(exit_price * qty, avg_price * qty)["total_charges"]
        else:
            pnl = round((exit_price - avg_price) * qty, 2)
            charges = calculate_intraday_charges(avg_price * qty, exit_price * qty)["total_charges"]
        net_pnl = round(pnl - charges, 2)
        self.realized_pnl = round(self.realized_pnl + pnl, 2)
        self.cash = round(self.cash + avg_price * qty + pnl, 2)

        for oid, ord_rec in self.orders.items():
            if ord_rec["symbol"] == symbol and ord_rec["status"] in ("filled", "partial"):
                ord_rec["status"] = reason.lower()

        rec = {
            "symbol": symbol,
            "qty": qty,
            "avg_price": avg_price,
            "exit_price": exit_price,
            "pnl": pnl,
            "charges": charges,
            "net_pnl": net_pnl,
            "reason": reason,
        }
        if self.audit:
            self.audit.log(reason, rec, now_utc=now_utc)
        notify_trade_event(reason, rec)
        return rec

    def check_exits(
        self,
        prices: Dict[str, float],
        now_utc: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        """Auto-close open positions whose live price hits stop or target."""
        closed: List[Dict[str, Any]] = []
        for symbol, pos in list(self.positions.items()):
            ltp = prices.get(symbol)
            if ltp is None:
                continue
            side = pos.get("side", "BUY")
            # Breakeven (+1R) & optional trailing stop update before checking exit
            risk_ps = float(pos.get("initial_risk", 0.0))
            if risk_ps > 0 and pos.get("be2_enabled"):
                avg_p = float(pos["avg_price"])
                if side == "BUY":
                    if ltp >= avg_p + risk_ps and pos["stop"] < avg_p:
                        pos["stop"] = avg_p
                        pos["be2_armed"] = True
                    trail_r = float(pos.get("trail_r", 0.0))
                    if trail_r > 0 and ltp > avg_p + risk_ps:
                        pos["stop"] = max(pos["stop"], round(ltp - trail_r * risk_ps, 2))
                else:
                    if ltp <= avg_p - risk_ps and pos["stop"] > avg_p:
                        pos["stop"] = avg_p
                        pos["be2_armed"] = True
                    trail_r = float(pos.get("trail_r", 0.0))
                    if trail_r > 0 and ltp < avg_p - risk_ps:
                        pos["stop"] = min(pos["stop"], round(ltp + trail_r * risk_ps, 2))

            hit_stop = (ltp >= pos["stop"]) if side == "SELL" else (ltp <= pos["stop"])
            hit_target = (ltp <= pos["target"]) if side == "SELL" else (ltp >= pos["target"])
            if hit_stop:
                rec = self.close_symbol(symbol, ltp, reason="EXIT_STOP", now_utc=now_utc)
                if rec:
                    closed.append(rec)
            elif hit_target:
                rec = self.close_symbol(symbol, ltp, reason="EXIT_TARGET", now_utc=now_utc)
                if rec:
                    closed.append(rec)
        return closed

    def flatten_all(
        self,
        prices: Dict[str, float],
        now_utc: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        """Close all open positions at given prices and cancel open bracket legs."""
        closed: List[Dict[str, Any]] = []
        for symbol in list(self.positions.keys()):
            price = prices.get(symbol)
            if price is None:
                raise BrokerError(f"Missing flatten price for open position {symbol}")
            rec = self.close_symbol(symbol, price, reason="FLATTEN", now_utc=now_utc)
            if rec:
                closed.append(rec)
        return closed
