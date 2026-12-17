"""Causal market regime, ATR(14), and NR7 compression filters (100% Python stdlib)."""

from typing import Any, Dict, List, Optional


def _ema(values: List[float], span: int) -> List[float]:
    if not values:
        return []
    alpha = 2.0 / (span + 1.0)
    out = [float(values[0])]
    for v in values[1:]:
        out.append(alpha * float(v) + (1.0 - alpha) * out[-1])
    return out


def compute_atr(daily_bars: List[Dict[str, Any]], period: int = 14) -> Optional[float]:
    """Compute ATR(period) from daily OHLC bars (expects chronological order)."""
    if len(daily_bars) < period + 1:
        return None
    trs: List[float] = []
    for i in range(1, len(daily_bars)):
        hi = float(daily_bars[i]["h"])
        lo = float(daily_bars[i]["l"])
        prev_c = float(daily_bars[i - 1]["c"])
        trs.append(max(hi - lo, abs(hi - prev_c), abs(lo - prev_c)))
    if len(trs) < period:
        return None
    return round(sum(trs[-period:]) / period, 4)


def is_nr7(daily_bars: List[Dict[str, Any]]) -> bool:
    """Return True if the latest completed daily bar has the narrowest range of the last 7 days."""
    if len(daily_bars) < 7:
        return False
    ranges = [float(b["h"]) - float(b["l"]) for b in daily_bars[-7:]]
    return ranges[-1] <= min(ranges[:-1])


def compute_market_regime(
    nifty_daily: List[Dict[str, Any]],
    vix_daily: Optional[List[Dict[str, Any]]] = None,
    max_vix: float = 25.0,
) -> Dict[str, Any]:
    """Compute strictly-causal market regime from yesterday's completed Nifty & VIX daily bars."""
    if len(nifty_daily) < 50:
        return {
            "n_up": True,
            "n_dn": False,
            "er10": 0.5,
            "vix": 15.0,
            "allow_long": True,
            "allow_short": True,
            "reason": "insufficient_history_neutral",
        }

    closes = [float(b["c"]) for b in nifty_daily]
    e20 = _ema(closes, 20)[-1]
    e50 = _ema(closes, 50)[-1]
    last_c = closes[-1]
    n_up = (last_c > e20) and (e20 > e50)
    n_dn = (last_c < e20) and (e20 < e50)

    diffs = [abs(closes[i] - closes[i - 1]) for i in range(len(closes) - 10, len(closes))]
    denom = sum(diffs)
    er10 = abs(closes[-1] - closes[-11]) / denom if denom > 1e-9 else 0.0

    vix = float(vix_daily[-1]["c"]) if vix_daily else 15.0
    vix_ok = vix <= max_vix
    allow_long = vix_ok and not (n_dn and er10 >= 0.35)
    allow_short = vix_ok and not (n_up and er10 >= 0.35)
    return {
        "n_up": n_up,
        "n_dn": n_dn,
        "er10": round(er10, 4),
        "vix": round(vix, 2),
        "allow_long": allow_long,
        "allow_short": allow_short,
        "reason": "ok" if vix_ok else f"vix_high_{vix:.1f}",
    }
