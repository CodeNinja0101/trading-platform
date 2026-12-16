"""NSE market, tick-size, stale-quote, and idempotency guards."""

from datetime import datetime, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from typing import Optional, Tuple


class GuardError(Exception):
    """Raised when a pre-trade safety guard rejects an order."""


def normalize_ticker(sym: str) -> str:
    """Normalize symbol while preserving .NS / .BO suffixes."""
    return sym.strip().upper()


def round_tick(price: float, tick: float = 0.05, mode: str = "nearest") -> float:
    """Round price to exact exchange tick multiples using Decimal."""
    d = Decimal(str(price))
    t = Decimal(str(tick))
    if t <= 0:
        raise ValueError("tick must be > 0")
    if mode == "nearest":
        rounding = ROUND_HALF_UP
    elif mode == "down":
        rounding = ROUND_FLOOR
    elif mode == "up":
        rounding = ROUND_CEILING
    else:
        raise ValueError(f"Unknown rounding mode: {mode}")
    steps = (d / t).quantize(Decimal("1"), rounding=rounding)
    return float(steps * t)


def make_client_order_id(date_str: str, symbol: str, setup: str, bar_index: int) -> str:
    """Create a deterministic, idempotent clientOrderId."""
    clean_date = date_str.replace("-", "").strip()
    clean_sym = normalize_ticker(symbol).replace(".", "_")
    clean_setup = setup.strip().lower()
    return f"{clean_date}-{clean_sym}-{clean_setup}-{int(bar_index)}"


def check_instrument_eligibility(
    symbol: str,
    series: str = "EQ",
    ltp: Optional[float] = None,
    upper_circuit: Optional[float] = None,
    lower_circuit: Optional[float] = None,
    circuit_buffer_pct: float = 1.5,
) -> Tuple[bool, str]:
    """Block T2T (BE/BZ) series for MIS and prices near upper/lower circuits."""
    ser = (series or "").strip().upper()
    if ser in ("BE", "BZ"):
        return False, f"{symbol} series {ser} (T2T) is not eligible for intraday MIS"
    if ltp is not None:
        buf = circuit_buffer_pct / 100.0
        if upper_circuit is not None and upper_circuit > 0 and ltp >= upper_circuit * (1.0 - buf):
            return False, f"{symbol} LTP {ltp} is within {circuit_buffer_pct}% of upper circuit {upper_circuit}"
        if lower_circuit is not None and lower_circuit > 0 and ltp <= lower_circuit * (1.0 + buf):
            return False, f"{symbol} LTP {ltp} is within {circuit_buffer_pct}% of lower circuit {lower_circuit}"
    return True, "OK"


def check_stale_quote(
    quote_ts_utc: datetime,
    now_utc: datetime,
    max_age_seconds: int = 10,
) -> Tuple[bool, str]:
    """Reject quotes older than max_age_seconds or >5s in the future."""
    delta = (now_utc - quote_ts_utc).total_seconds()
    if delta < -5.0:
        return False, f"Quote timestamp is {-delta:.1f}s in the future"
    if delta > max_age_seconds:
        return False, f"Quote is stale ({delta:.1f}s > {max_age_seconds}s)"
    return True, "OK"
