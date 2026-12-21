"""5-minute bar-close paper trading loop with 15:15 IST auto-flatten."""

import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from adapters.paper_broker import PaperBroker
from core.audit import AuditLogger
from core.state import DailyState, ist_date_str
from engine.orb_runner import _ist_hhmm, evaluate_and_execute_orb


def run_paper_loop(
    symbols: List[str],
    cfg: Dict[str, Any],
    fetch_fn: Callable[[str, datetime], Tuple[List[Dict[str, Any]], Dict[str, Any]]],
    broker: PaperBroker,
    daily_state: DailyState,
    audit: Optional[AuditLogger] = None,
    now_fn: Optional[Callable[[], datetime]] = None,
    sleep_fn: Optional[Callable[[float], None]] = None,
    poll_seconds: float = 300.0,
    max_iterations: int = 80,
    scanner_fn: Optional[Callable[[datetime], List[str]]] = None,
    regime_fn: Optional[Callable[[datetime], Optional[Dict[str, Any]]]] = None,
    daily_bars_fn: Optional[Callable[[str], Optional[List[Dict[str, Any]]]]] = None,
) -> List[Dict[str, Any]]:
    """Run bar-close ORB evaluation across symbols until flat_by IST or max_iterations."""
    now_fn = now_fn or (lambda: datetime.now(timezone.utc))
    sleep_fn = sleep_fn or time.sleep
    events: List[Dict[str, Any]] = []

    for _ in range(max_iterations):
        now_utc = now_fn()
        hhmm = _ist_hhmm(now_utc)
        active_symbols = scanner_fn(now_utc) if scanner_fn is not None else symbols
        regime = regime_fn(now_utc) if regime_fn is not None else None
        if hhmm >= cfg["flat_by"]:
            if broker.positions:
                prices = {}
                for sym, pos in list(broker.positions.items()):
                    try:
                        _, q = fetch_fn(sym, now_utc)
                        prices[sym] = float(q["ltp"])
                    except Exception as exc:
                        prices[sym] = float(pos["avg_price"])
                        if audit:
                            audit.log("FETCH_ERROR", {"symbol": sym, "error": str(exc)}, now_utc=now_utc)
                closed = broker.flatten_all(prices, now_utc=now_utc)
                daily_state.record_flatten(closed)
                events.append({"time": hhmm, "event": "FLATTENED", "closed": closed})
            break

        if broker.positions:
            prices = {}
            for sym in list(broker.positions):
                try:
                    _, q = fetch_fn(sym, now_utc)
                    prices[sym] = float(q["ltp"])
                except Exception as exc:
                    if audit:
                        audit.log("FETCH_ERROR", {"symbol": sym, "error": str(exc)}, now_utc=now_utc)
            exited = broker.check_exits(prices, now_utc=now_utc)
            if exited:
                daily_state.record_flatten(exited)
                for ex in exited:
                    events.append({"time": hhmm, "symbol": ex["symbol"], "decision": ex["reason"], "pnl": ex["pnl"]})

        for sym in active_symbols:
            if sym in broker.positions:
                events.append({"time": hhmm, "symbol": sym, "status": "HOLD", "decision": "HOLD", "reason": "position open; monitoring stop/target"})
                continue
            try:
                bars, quote = fetch_fn(sym, now_utc)
                d_bars = daily_bars_fn(sym) if daily_bars_fn is not None else None
                res = evaluate_and_execute_orb(
                    sym,
                    bars,
                    quote,
                    cfg,
                    broker,
                    daily_state.data["positions"],
                    now_utc,
                    audit=audit,
                    daily_state=daily_state,
                    daily_bars=d_bars,
                    regime=regime,
                )
            except Exception as exc:
                if audit:
                    audit.log("FETCH_ERROR", {"symbol": sym, "error": str(exc)}, now_utc=now_utc)
                events.append({"time": hhmm, "symbol": sym, "status": "ERROR", "decision": "ERROR", "reason": str(exc)})
                continue
            if res["status"] == "PASS" and sym in broker.positions:
                daily_state.data.setdefault("position_details", {})[sym] = broker.positions[sym]
                daily_state.save()
            decision = "ENTER" if res["status"] == "PASS" else res["status"]
            events.append({"time": hhmm, "symbol": sym, "status": res["status"], "decision": decision, "reason": res.get("reason")})

        sleep_fn(poll_seconds)

    return events
