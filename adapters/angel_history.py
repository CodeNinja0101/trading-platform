"""2-year (730d) FIVE_MINUTE historical candle fetcher via Angel One SmartAPI with local cache."""

import json
import pathlib
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from adapters.angel_broker import AngelOneBroker
from adapters.angel_scrip import AngelScripMaster
from core.guards import normalize_ticker

IST_OFFSET = timedelta(hours=5, minutes=30)
CACHE_DIR = pathlib.Path(__file__).resolve().parent.parent / "state" / "hist_cache"


def _parse_angel_candles(raw_rows: List[List[Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Group Angel One [timestamp, o, h, l, c, v] rows by IST date."""
    days: Dict[str, List[Dict[str, Any]]] = {}
    for row in raw_rows:
        if len(row) < 6:
            continue
        ts_str, o, h, l, c, v = row[0], row[1], row[2], row[3], row[4], row[5]
        dt = datetime.fromisoformat(str(ts_str))
        if dt.tzinfo is None:
            dt_ist = dt
        else:
            dt_ist = dt.astimezone(timezone.utc) + IST_OFFSET
        mins = dt_ist.hour * 60 + dt_ist.minute
        if 555 <= mins < 930:
            d_str = dt_ist.date().isoformat()
            days.setdefault(d_str, []).append({
                "t": int((dt_ist - IST_OFFSET).replace(tzinfo=timezone.utc).timestamp()),
                "mins": mins,
                "o": float(o),
                "h": float(h),
                "l": float(l),
                "c": float(c),
                "v": float(v or 0.0),
            })
    for d in days:
        days[d].sort(key=lambda b: b["mins"])
    return {d: bars for d, bars in days.items() if len(bars) >= 60}


def fetch_2y_5m_angel(
    symbol: str,
    broker: Optional[AngelOneBroker] = None,
    scrip_master: Optional[AngelScripMaster] = None,
    days_back: int = 730,
    chunk_days: int = 90,
    cache_dir: pathlib.Path = CACHE_DIR,
) -> Dict[str, List[Dict[str, Any]]]:
    """Fetch up to 2 years of 5-minute NSE bars in 90-day chunks and cache locally."""
    sym = normalize_ticker(symbol)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cpath = cache_dir / f"{sym.replace('.', '_')}_5m_{days_back}d.json"
    if cpath.exists():
        return json.loads(cpath.read_text(encoding="utf-8"))

    broker = broker or AngelOneBroker()
    if not broker.jwt_token:
        broker.login()
    sm = scrip_master or AngelScripMaster()
    if not sm.load_cache():
        sm.refresh()
    meta = sm.lookup(sym)

    now_ist = datetime.now(timezone.utc) + IST_OFFSET
    start_ist = now_ist - timedelta(days=days_back)
    merged: Dict[str, List[Dict[str, Any]]] = {}

    cur = start_ist
    while cur < now_ist:
        nxt = min(now_ist, cur + timedelta(days=chunk_days))
        resp = broker.get_candle_data(
            exchange=meta.get("exch_seg", "NSE"),
            symboltoken=meta["token"],
            interval="FIVE_MINUTE",
            fromdate=cur.strftime("%Y-%m-%d 09:15"),
            todate=nxt.strftime("%Y-%m-%d 15:30"),
        )
        parsed = _parse_angel_candles(resp.get("data") or [])
        merged.update(parsed)
        cur = nxt + timedelta(days=1)
        time.sleep(0.35)  # stay well under Angel One rate limits

    cpath.write_text(json.dumps(merged), encoding="utf-8")
    return merged
