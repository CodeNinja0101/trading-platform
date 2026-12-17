"""NSE intraday MIS equity charge calculator and net reward-to-risk evaluator."""

from typing import Dict


def calculate_intraday_charges(
    buy_value: float,
    sell_value: float,
    brokerage_per_order: float = 20.0,
    brokerage_pct: float = 0.0003,
) -> Dict[str, float]:
    """Compute NSE intraday equity (MIS) statutory and brokerage charges."""
    buy_brokerage = min(brokerage_per_order, buy_value * brokerage_pct) if buy_value > 0 else 0.0
    sell_brokerage = min(brokerage_per_order, sell_value * brokerage_pct) if sell_value > 0 else 0.0
    brokerage = buy_brokerage + sell_brokerage

    stt = float(round(sell_value * 0.00025))
    exchange_txn = (buy_value + sell_value) * 0.0000297
    sebi_fee = (buy_value + sell_value) * 0.000001
    stamp_duty = float(round(buy_value * 0.00003))
    gst = 0.18 * (brokerage + exchange_txn + sebi_fee)
    total_charges = round(brokerage + stt + exchange_txn + sebi_fee + stamp_duty + gst, 2)

    return {
        "brokerage": round(brokerage, 2),
        "stt": stt,
        "exchange_txn": round(exchange_txn, 2),
        "sebi_fee": round(sebi_fee, 4),
        "stamp_duty": stamp_duty,
        "gst": round(gst, 2),
        "total_charges": total_charges,
    }


def net_reward_risk(
    entry: float,
    stop: float,
    target: float,
    qty: int,
    min_rr_net: float = 1.5,
    side: str = "BUY",
) -> Dict[str, float | bool]:
    """Compute gross and net-of-charges reward-to-risk for a long (BUY) or short (SELL) intraday trade."""
    if qty <= 0:
        raise ValueError("Quantity must be greater than 0.")
    s = side.strip().upper()
    if s == "BUY":
        if not (stop < entry < target):
            raise ValueError("BUY requires stop < entry < target.")
        gross_reward = round((target - entry) * qty, 2)
        gross_risk = round((entry - stop) * qty, 2)
        charges_at_target = calculate_intraday_charges(entry * qty, target * qty)["total_charges"]
        charges_at_stop = calculate_intraday_charges(entry * qty, stop * qty)["total_charges"]
    elif s == "SELL":
        if not (target < entry < stop):
            raise ValueError("SELL requires target < entry < stop.")
        gross_reward = round((entry - target) * qty, 2)
        gross_risk = round((stop - entry) * qty, 2)
        charges_at_target = calculate_intraday_charges(target * qty, entry * qty)["total_charges"]
        charges_at_stop = calculate_intraday_charges(stop * qty, entry * qty)["total_charges"]
    else:
        raise ValueError(f"Unknown side: {side}")

    net_reward = round(gross_reward - charges_at_target, 2)
    net_risk = round(gross_risk + charges_at_stop, 2)
    net_rr = round(net_reward / net_risk, 4) if net_risk > 0 else 0.0
    passes = bool(net_reward > 0 and net_rr >= min_rr_net)

    return {
        "gross_reward": gross_reward,
        "gross_risk": gross_risk,
        "charges_at_target": charges_at_target,
        "charges_at_stop": charges_at_stop,
        "net_reward": net_reward,
        "net_risk": net_risk,
        "net_rr": net_rr,
        "passes": passes,
    }
