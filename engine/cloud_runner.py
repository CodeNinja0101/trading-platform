"""Headless CLI runner for GitHub Actions / scheduled cloud paper trading."""

import argparse
import json
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from adapters.paper_broker import PaperBroker
from adapters.universe_scanner import select_top_rvol_symbols
from core.audit import AuditLogger
from core.config import load_config
from core.regime import compute_market_regime
from core.state import DailyState
from engine.paper_loop import run_paper_loop
from web.dashboard import fetch_yahoo_5m

IST_OFFSET = timedelta(hours=5, minutes=30)
LIQUID_NIFTY_POOL = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS",
    "LT.NS", "SBIN.NS", "AXISBANK.NS", "BHARTIARTL.NS", "ITC.NS",
    "KOTAKBANK.NS", "SUNPHARMA.NS", "TATASTEEL.NS", "MARUTI.NS", "TITAN.NS",
    "BAJFINANCE.NS", "HINDUNILVR.NS", "ASIANPAINT.NS", "WIPRO.NS", "HCLTECH.NS",
    "TRENT.NS", "BEL.NS", "NTPC.NS", "ADANIENT.NS", "POWERGRID.NS",
]


def _fetch_daily_ohlc(symbol: str, rng: str = "6mo") -> List[Dict[str, Any]]:
    url = f"https://query2.finance.yahoo.com/v8/finance/chart/{symbol}?range={rng}&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    doc = json.loads(urllib.request.urlopen(req, timeout=10).read().decode("utf-8"))
    q = doc["chart"]["result"][0]["indicators"]["quote"][0]
    out: List[Dict[str, Any]] = []
    for h, l, c in zip(q["high"], q["low"], q["close"]):
        if None not in (h, l, c):
            out.append({"h": float(h), "l": float(l), "c": float(c)})
    return out


def _build_daily_bars_fn():
    cache: Dict[str, List[Dict[str, Any]]] = {}

    def _get(sym: str) -> List[Dict[str, Any]]:
        if sym not in cache:
            try:
                cache[sym] = _fetch_daily_ohlc(sym, rng="2mo")[:-1]
            except Exception:
                cache[sym] = []
        return cache[sym]

    return _get


def _build_regime_fn():
    cache: Dict[str, Any] = {"done": False, "regime": None}

    def _get_regime(_now_utc: datetime) -> Optional[Dict[str, Any]]:
        if not cache["done"]:
            cache["done"] = True
            try:
                nifty_d = _fetch_daily_ohlc("%5ENSEI")[:-1]
                vix_d = _fetch_daily_ohlc("%5EINDIAVIX")[:-1]
                cache["regime"] = compute_market_regime(nifty_d, vix_d)
            except Exception:
                cache["regime"] = None
        return cache["regime"]

    return _get_regime


def _build_scanner_fn(fallback_symbols: List[str], cfg: Dict[str, Any]):
    cache: Dict[str, Any] = {"selected": None}
    min_rvol = float(cfg.get("min_rvol", 1.5))
    top_n = int(cfg.get("top_universe_n", 15))

    def _scan(now_utc: datetime) -> List[str]:
        hhmm = (now_utc + IST_OFFSET).strftime("%H:%M")
        if cache["selected"] is not None:
            return cache["selected"]
        if hhmm < cfg.get("no_entries_before", "09:30"):
            return fallback_symbols

        def _stats(sym: str):
            try:
                _, q = fetch_yahoo_5m(sym)
                if q.get("rvol") is not None and q.get("ltp"):
                    return (float(q["rvol"]), float(q["ltp"]))
            except Exception:
                return None
            return None

        pool = list(dict.fromkeys(fallback_symbols + LIQUID_NIFTY_POOL))
        ranked = select_top_rvol_symbols(pool, _stats, top_n=top_n, min_rvol=min_rvol)
        if ranked:
            cache["selected"] = [r["symbol"] for r in ranked]
            return cache["selected"]
        if hhmm >= "09:40":
            cache["selected"] = list(fallback_symbols)
        return list(fallback_symbols)

    return _scan


def run_cli(
    symbols: List[str],
    config_path: str = "config/small_step.json",
    state_dir: str = "state",
    log_dir: str = "logs",
    once: bool = False,
    poll_seconds: float = 300.0,
    fetch_fn=None,
    enable_scanner: bool = True,
) -> int:
    """Run headless paper ORB loop until 15:15 IST (or 1 cycle with --once)."""
    cfg = load_config(config_path)
    audit = AuditLogger(log_dir=log_dir)
    ds = DailyState(state_dir=state_dir)
    broker = PaperBroker(initial_cash=cfg["budget"], audit=audit)
    for sym, pos in (ds.data.get("position_details") or {}).items():
        broker.positions[sym] = dict(pos)
        broker.cash = round(broker.cash - pos["qty"] * pos["avg_price"], 2)

    fetcher = fetch_fn or (lambda sym, _now: fetch_yahoo_5m(sym))
    scanner_fn = _build_scanner_fn(symbols, cfg) if (enable_scanner and fetch_fn is None) else None
    regime_fn = _build_regime_fn() if fetch_fn is None else None
    daily_bars_fn = _build_daily_bars_fn() if fetch_fn is None else None

    events = run_paper_loop(
        symbols=symbols,
        cfg=cfg,
        fetch_fn=fetcher,
        broker=broker,
        daily_state=ds,
        audit=audit,
        sleep_fn=(lambda _: None) if once else None,
        poll_seconds=0.0 if once else poll_seconds,
        max_iterations=1 if once else 75,
        scanner_fn=scanner_fn,
        regime_fn=regime_fn,
        daily_bars_fn=daily_bars_fn,
    )
    print(f"Completed {len(events)} evaluation(s). Realized PnL: ₹{ds.data['realized_pnl']} (Net ₹{ds.data.get('net_realized_pnl', ds.data['realized_pnl'])})")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Headless paper trading runner for Indian equities.")
    p.add_argument("--symbols", default="RELIANCE.NS,TCS.NS,LT.NS,INFY.NS,HDFCBANK.NS")
    p.add_argument("--config", default="config/small_step.json")
    p.add_argument("--state-dir", default="state")
    p.add_argument("--log-dir", default="logs")
    p.add_argument("--once", action="store_true", help="Run a single evaluation cycle and exit.")
    p.add_argument("--poll-seconds", type=float, default=300.0)
    args = p.parse_args(argv)
    syms = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    return run_cli(syms, args.config, args.state_dir, args.log_dir, args.once, args.poll_seconds)


if __name__ == "__main__":
    sys.exit(main())
