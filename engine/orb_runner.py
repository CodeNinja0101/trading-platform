"""End-to-end Phase 1 ORB runner integrating guards, net-of-charges R:R, Kronos cone, paper broker, and audit."""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from adapters.kronos_cone import predict_cone
from adapters.nse_data import closed_bars_until
from adapters.paper_broker import PaperBroker
from core.audit import AuditLogger
from core.charges import net_reward_risk
from core.regime import compute_atr, is_nr7
from core.state import DailyState
from core.guards import (
    check_instrument_eligibility,
    check_stale_quote,
    make_client_order_id,
    normalize_ticker,
    round_tick,
)

IST_OFFSET = timedelta(hours=5, minutes=30)


def _ist_hhmm(now_utc: datetime) -> str:
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    return (now_utc + IST_OFFSET).strftime("%H:%M")


def _ist_date(now_utc: datetime) -> str:
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    return (now_utc + IST_OFFSET).date().isoformat()


def evaluate_and_execute_orb(
    symbol: str,
    bars: List[Dict[str, Any]],
    quote: Dict[str, Any],
    cfg: Dict[str, Any],
    broker: PaperBroker,
    local_positions: Dict[str, int],
    now_utc: datetime,
    audit: Optional[AuditLogger] = None,
    daily_state: Optional[DailyState] = None,
    or_bars: int = 3,
    target_r: float = 2.0,
    rvol: Optional[float] = None,
    daily_bars: Optional[List[Dict[str, Any]]] = None,
    regime: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run all Constitution guards, ORB trigger, net-R:R, Kronos cone, and paper order."""
    sym = normalize_ticker(symbol)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)

    # 1. Broker-truth reconciliation before any decision
    ok_rec, diffs = broker.reconcile(local_positions)
    if not ok_rec:
        res = {"status": "BLOCK", "reason": f"reconciliation mismatch: {diffs}"}
        if audit:
            audit.log("BLOCK", {"symbol": sym, **res}, now_utc=now_utc)
        return res

    # 2. Session window & auto-flatten guard
    hhmm = _ist_hhmm(now_utc)
    if hhmm >= cfg["flat_by"]:
        rec = broker.close_symbol(sym, quote["ltp"], reason="FLATTEN", now_utc=now_utc) if sym in broker.positions else None
        flattened = [rec] if rec else []
        if daily_state is not None and flattened:
            daily_state.record_flatten(flattened)
        return {"status": "FLATTENED", "reason": f"past flat_by {cfg['flat_by']} IST", "closed": flattened}
    if hhmm < cfg["no_entries_before"] or hhmm > cfg["no_entries_after"]:
        res = {"status": "BLOCK", "reason": f"outside entry window ({hhmm} IST)"}
        if audit:
            audit.log("BLOCK", {"symbol": sym, **res}, now_utc=now_utc)
        return res

    # 3. Stale-tick & instrument eligibility guards
    q_ts = quote["ts_utc"]
    if isinstance(q_ts, (int, float)):
        q_dt = datetime.fromtimestamp(q_ts, tz=timezone.utc)
    else:
        q_dt = q_ts if q_ts.tzinfo else q_ts.replace(tzinfo=timezone.utc)
    ok_stale, stale_why = check_stale_quote(q_dt, now_utc, cfg.get("stale_quote_seconds", 10))
    if not ok_stale:
        res = {"status": "BLOCK", "reason": stale_why}
        if audit:
            audit.log("BLOCK", {"symbol": sym, **res}, now_utc=now_utc)
        return res

    ok_elig, elig_why = check_instrument_eligibility(
        sym,
        series=quote.get("series", "EQ"),
        ltp=quote.get("ltp"),
        upper_circuit=quote.get("upper_circuit"),
        lower_circuit=quote.get("lower_circuit"),
        circuit_buffer_pct=cfg.get("circuit_buffer_pct", 1.5),
    )
    if not ok_elig:
        res = {"status": "BLOCK", "reason": elig_why}
        if audit:
            audit.log("BLOCK", {"symbol": sym, **res}, now_utc=now_utc)
        return res

    # 4. Opening RVOL filter (if rvol supplied via quote or arg)
    eff_rvol = rvol if rvol is not None else quote.get("rvol")
    min_rvol = float(cfg.get("min_rvol", 1.5))
    if eff_rvol is not None and float(eff_rvol) < min_rvol:
        res = {"status": "BLOCK", "reason": f"RVOL {float(eff_rvol):.2f} < min_rvol {min_rvol:.2f}"}
        if audit:
            audit.log("BLOCK", {"symbol": sym, **res}, now_utc=now_utc)
        return res

    # 4b. Optional NR7 compression filter on yesterday's daily bars
    if cfg.get("require_nr7", False) and daily_bars and not is_nr7(daily_bars):
        res = {"status": "BLOCK", "reason": "daily range not NR7"}
        if audit:
            audit.log("BLOCK", {"symbol": sym, **res}, now_utc=now_utc)
        return res

    # 5. Strictly closed bars ORB check (Long + optional Short MIS)
    closed = closed_bars_until(bars, now_utc, interval_sec=300)
    if len(closed) <= or_bars:
        return {"status": "WAITING", "reason": "opening range still forming or no post-OR bar closed"}

    or_slice = closed[:or_bars]
    or_high = max(b["h"] for b in or_slice)
    or_low = min(b["l"] for b in or_slice)
    allow_short = bool(cfg.get("allow_short_mis", False))
    trigger_idx = None
    side = None
    for idx in range(or_bars, len(closed)):
        if closed[idx]["c"] > or_high:
            trigger_idx = idx
            side = "BUY"
            break
        if allow_short and closed[idx]["c"] < or_low:
            trigger_idx = idx
            side = "SELL"
            break
    if trigger_idx is None or side is None:
        return {"status": "WAITING", "reason": f"no closed bar outside OR [{or_low}, {or_high}]"}

    # 5b. Optional market regime gating (strictly causal from yesterday's close)
    if regime is not None:
        if side == "BUY" and not regime.get("allow_long", True):
            res = {"status": "BLOCK", "reason": f"regime blocks BUY ({regime.get('reason', 'trend/vix')})"}
            if audit:
                audit.log("BLOCK", {"symbol": sym, **res}, now_utc=now_utc)
            return res
        if side == "SELL" and not regime.get("allow_short", True):
            res = {"status": "BLOCK", "reason": f"regime blocks SELL ({regime.get('reason', 'trend/vix')})"}
            if audit:
                audit.log("BLOCK", {"symbol": sym, **res}, now_utc=now_utc)
            return res

    max_age = int(cfg.get("max_trigger_age_bars", 1))
    trigger_age = (len(closed) - 1) - trigger_idx
    if trigger_age > max_age:
        res = {"status": "BLOCK", "reason": f"late breakout ({side}): triggered {trigger_age} bars ago (max {max_age})"}
        if audit:
            audit.log("BLOCK", {"symbol": sym, **res}, now_utc=now_utc)
        return res

    tick = cfg.get("tick_size", 0.05)
    or_mid = (or_high + or_low) / 2.0
    atr14 = compute_atr(daily_bars, period=14) if daily_bars else None
    atr_mult = float(cfg.get("atr_stop_mult", 0.0))
    entry = round_tick(closed[trigger_idx]["c"], tick, "nearest")
    if side == "BUY":
        raw_stop = or_mid
        if atr14 is not None and atr_mult > 0:
            raw_stop = min(raw_stop, entry - atr14 * atr_mult)
        stop = round_tick(raw_stop, tick, "down")
        if stop >= entry:
            return {"status": "BLOCK", "reason": f"stop {stop} >= entry {entry}"}
        risk_ps = entry - stop
        target = round_tick(entry + target_r * risk_ps, tick, "up")
    else:
        raw_stop = or_mid
        if atr14 is not None and atr_mult > 0:
            raw_stop = max(raw_stop, entry + atr14 * atr_mult)
        stop = round_tick(raw_stop, tick, "up")
        if stop <= entry:
            return {"status": "BLOCK", "reason": f"stop {stop} <= entry {entry}"}
        risk_ps = stop - entry
        target = round_tick(entry - target_r * risk_ps, tick, "down")

    # 5. Position sizing (INR risk & max order caps)
    qty_by_risk = int(cfg["max_loss_per_trade_inr"] // risk_ps)
    qty_by_order = int(cfg["max_order_inr"] // entry)
    qty = min(qty_by_risk, qty_by_order)
    if qty <= 0 or qty * entry < cfg["min_order_inr"]:
        res = {"status": "BLOCK", "reason": f"sized qty {qty} under min_order_inr"}
        if audit:
            audit.log("BLOCK", {"symbol": sym, **res}, now_utc=now_utc)
        return res

    # 6. Net-of-charges R:R check
    rr = net_reward_risk(entry, stop, target, qty, min_rr_net=cfg.get("min_reward_risk_net", 1.5), side=side)
    if not rr["passes"]:
        res = {"status": "BLOCK", "reason": f"net R:R {rr['net_rr']} < {cfg.get('min_reward_risk_net', 1.5)}", "rr": rr}
        if audit:
            audit.log("BLOCK", {"symbol": sym, **res}, now_utc=now_utc)
        return res

    # 6b. Available cash check before order submission
    order_notional = round(qty * entry, 2)
    if order_notional > broker.cash + 1e-6:
        res = {"status": "BLOCK", "reason": f"insufficient cash: need {order_notional:.2f}, have {broker.cash:.2f}"}
        if audit:
            audit.log("BLOCK", {"symbol": sym, **res}, now_utc=now_utc)
        return res

    # 6c. Persistent daily trade count & daily max loss check
    if daily_state is not None:
        ok_day, day_why = daily_state.can_take_trade(
            rr["net_risk"],
            int(cfg.get("max_trades_per_day", 3)),
            float(cfg.get("max_daily_loss_inr", 1500)),
        )
        if not ok_day:
            res = {"status": "BLOCK", "reason": day_why}
            if audit:
                audit.log("BLOCK", {"symbol": sym, **res}, now_utc=now_utc)
            return res

    # 7. Optional Kronos cone (non-blocking metadata in Phase 1)
    cone = predict_cone(closed)

    # 8. Idempotent paper order submission
    cid = make_client_order_id(_ist_date(now_utc), sym, f"orb_{side.lower()}", trigger_idx)
    order = broker.submit_bracket_order(
        cid,
        sym,
        qty,
        entry,
        stop,
        target,
        now_utc=now_utc,
        side=side,
        be2_enabled=bool(cfg.get("be2_enabled", True)),
        trail_r=float(cfg.get("trail_r", 0.0)),
    )
    if not order.get("duplicate"):
        if daily_state is not None:
            daily_state.record_entry(sym, order["fill_qty"], rr["net_risk"])
            if local_positions is not daily_state.data["positions"]:
                local_positions[sym] = local_positions.get(sym, 0) + order["fill_qty"]
        else:
            local_positions[sym] = local_positions.get(sym, 0) + order["fill_qty"]

    return {
        "status": "PASS",
        "symbol": sym,
        "order": order,
        "net_rr": rr,
        "kronos": cone,
    }
