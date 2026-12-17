"""Dynamic Nifty 500 + F&O pre-market / opening RVOL Top-N universe scanner (100% Python stdlib)."""

import csv
import io
import json
import pathlib
import time
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.guards import normalize_ticker

NIFTY500_CSV_URL = "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv"
DEFAULT_CACHE_PATH = pathlib.Path(__file__).resolve().parent.parent / "state" / "nifty500_cache.json"
FALLBACK_UNIVERSE = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS",
    "LT.NS", "SBIN.NS", "AXISBANK.NS", "BHARTIARTL.NS", "ITC.NS",
    "KOTAKBANK.NS", "SUNPHARMA.NS", "TATASTEEL.NS", "MARUTI.NS", "TITAN.NS",
    "BAJFINANCE.NS", "HINDUNILVR.NS", "ASIANPAINT.NS", "WIPRO.NS", "HCLTECH.NS",
]


def fetch_nifty500_symbols(
    cache_path: pathlib.Path = DEFAULT_CACHE_PATH,
    ttl_seconds: int = 7 * 86400,
    timeout: int = 15,
) -> List[str]:
    """Return Nifty 500 `.NS` tickers from local cache or NSE archive CSV, with offline fallback."""
    if cache_path.exists():
        try:
            doc = json.loads(cache_path.read_text(encoding="utf-8"))
            if time.time() - float(doc.get("fetched_at", 0)) < ttl_seconds and doc.get("symbols"):
                return list(doc["symbols"])
        except Exception:
            pass

    try:
        req = urllib.request.Request(NIFTY500_CSV_URL, headers={"User-Agent": "Mozilla/5.0"})
        raw = urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", errors="ignore")
        rows = list(csv.DictReader(io.StringIO(raw)))
        syms = [normalize_ticker(f"{r['Symbol'].strip()}.NS") for r in rows if r.get("Symbol")]
        if syms:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps({"fetched_at": time.time(), "symbols": syms}), encoding="utf-8")
            return syms
    except Exception:
        if cache_path.exists():
            try:
                doc = json.loads(cache_path.read_text(encoding="utf-8"))
                if doc.get("symbols"):
                    return list(doc["symbols"])
            except Exception:
                pass

    return list(FALLBACK_UNIVERSE)


def compute_opening_rvol(
    today_or_bars: List[Dict[str, Any]],
    prev_or_volumes: List[float],
) -> float:
    """Compute opening range relative volume: today's OR volume / mean(previous OR volumes)."""
    if not today_or_bars:
        return 0.0
    today_vol = sum(float(b.get("v", 0.0)) for b in today_or_bars)
    valid_prev = [float(v) for v in prev_or_volumes if v > 0]
    if not valid_prev:
        return 1.0 if today_vol > 0 else 0.0
    avg_prev = sum(valid_prev[-10:]) / len(valid_prev[-10:])
    return round(today_vol / avg_prev, 3) if avg_prev > 0 else 0.0


def select_top_rvol_symbols(
    candidates: List[str],
    stats_fn: Callable[[str], Optional[Tuple[float, float]]],
    top_n: int = 15,
    min_rvol: float = 1.5,
    min_price: float = 50.0,
) -> List[Dict[str, Any]]:
    """Rank candidates by opening RVOL and return top_n passing min_rvol & min_price.

    stats_fn(symbol) -> (rvol, ltp) or None if unavailable.
    """
    ranked: List[Dict[str, Any]] = []
    for sym in candidates:
        res = stats_fn(sym)
        if not res:
            continue
        rvol, ltp = float(res[0]), float(res[1])
        if ltp >= min_price and rvol >= min_rvol:
            ranked.append({"symbol": normalize_ticker(sym), "rvol": round(rvol, 3), "ltp": round(ltp, 2)})
    ranked.sort(key=lambda x: x["rvol"], reverse=True)
    return ranked[:top_n]
