"""Angel One OpenAPIScripMaster.json lookup and local cache for NSE/BSE symbol tokens."""

import json
import os
import urllib.request
from typing import Any, Dict, List, Optional

SCRIP_MASTER_URL = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"


class ScripMasterError(Exception):
    """Raised when scrip master cannot be loaded or symbol is not found."""


def to_angel_symbol(symbol: str) -> tuple[str, str]:
    """Convert RELIANCE.NS -> ('RELIANCE-EQ', 'NSE'), TCS.BO -> ('TCS', 'BSE')."""
    s = symbol.strip().upper()
    if s.endswith(".NS"):
        return f"{s[:-3]}-EQ", "NSE"
    if s.endswith(".BO"):
        return s[:-3], "BSE"
    if s.endswith("-EQ"):
        return s, "NSE"
    return f"{s}-EQ", "NSE"


class AngelScripMaster:
    """Offline-first cache and lookup for Angel One symbol tokens and tick sizes."""

    def __init__(self, cache_path: str = "cache/angel_scrip_master.json"):
        self.cache_path = cache_path
        self._index: Dict[tuple[str, str], Dict[str, Any]] = {}

    def load_rows(self, rows: List[Dict[str, Any]]) -> None:
        self._index.clear()
        for r in rows:
            exch = str(r.get("exch_seg") or "").strip().upper()
            tsym = str(r.get("symbol") or "").strip().upper()
            if exch in ("NSE", "BSE") and tsym:
                self._index[(tsym, exch)] = {
                    "symbol": tsym,
                    "token": str(r.get("token") or ""),
                    "exch_seg": exch,
                    "tick_size": float(r.get("tick_size") or 5.0) / 100.0 if float(r.get("tick_size") or 0) >= 1 else float(r.get("tick_size") or 0.05),
                    "lotsize": int(float(r.get("lotsize") or 1)),
                }

    def load_cache(self) -> bool:
        if not os.path.exists(self.cache_path):
            return False
        with open(self.cache_path, "r", encoding="utf-8") as f:
            self.load_rows(json.load(f))
        return True

    def refresh(self, timeout: int = 30) -> int:
        req = urllib.request.Request(SCRIP_MASTER_URL, headers={"User-Agent": "indian-trading-platform/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            rows = json.loads(resp.read().decode("utf-8"))
        os.makedirs(os.path.dirname(self.cache_path) or ".", exist_ok=True)
        with open(self.cache_path, "w", encoding="utf-8") as f:
            json.dump(rows, f)
        self.load_rows(rows)
        return len(self._index)

    def lookup(self, symbol: str) -> Dict[str, Any]:
        tsym, exch = to_angel_symbol(symbol)
        hit = self._index.get((tsym, exch))
        if not hit:
            raise ScripMasterError(f"Token not found for {symbol} ({tsym} on {exch})")
        return dict(hit)
