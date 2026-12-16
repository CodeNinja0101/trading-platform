"""NSE quote & bar normalizer with strictly-causal closed-bar filtering."""

import json
import pathlib
from datetime import datetime, timezone
from typing import Any, Dict, List


def normalize_quote(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize a quote dict from nse-live or offline fixture."""
    sym = str(raw.get("symbol") or raw.get("sc_code") or "").strip().upper()
    ltp = raw.get("lastPrice", raw.get("last_price", raw.get("ltp", 0.0)))
    ts = raw.get("last_update_time", raw.get("ts_utc"))
    if ts is None:
        ts = int(datetime.now(timezone.utc).timestamp())
    return {
        "symbol": sym,
        "ltp": float(ltp) if ltp is not None else 0.0,
        "series": str(raw.get("series") or "EQ").strip().upper(),
        "upper_circuit": raw.get("upper_circuit_limit", raw.get("upper_circuit")),
        "lower_circuit": raw.get("lower_circuit_limit", raw.get("lower_circuit")),
        "ts_utc": ts,
    }


def load_offline_bars(path: str) -> Dict[str, Any]:
    """Load an offline JSON chart fixture."""
    path_obj = pathlib.Path(path)
    if not path_obj.exists():
        raise FileNotFoundError(f"Bars file not found: {path}")
    data = json.loads(path_obj.read_text(encoding="utf-8"))
    return {
        "symbol": str(data.get("symbol", "")).strip().upper(),
        "bars": data.get("bars", []),
        "prev_close": data.get("prev_close"),
    }


def closed_bars_until(
    bars: List[Dict[str, Any]],
    now_utc: datetime,
    interval_sec: int = 300,
) -> List[Dict[str, Any]]:
    """Filter bars to strictly closed bars (no lookahead: t + interval <= now)."""
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    cutoff = int(now_utc.timestamp())
    return [b for b in bars if int(b["t"]) + interval_sec <= cutoff]
