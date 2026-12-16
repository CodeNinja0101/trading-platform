"""Headless CLI runner for GitHub Actions / scheduled cloud paper trading."""

import argparse
import os
import sys
from datetime import datetime, timezone
from typing import List, Optional

from adapters.paper_broker import PaperBroker
from core.audit import AuditLogger
from core.config import load_config
from core.state import DailyState
from engine.paper_loop import run_paper_loop
from web.dashboard import fetch_yahoo_5m


def run_cli(
    symbols: List[str],
    config_path: str = "config/small_step.json",
    state_dir: str = "state",
    log_dir: str = "logs",
    once: bool = False,
    poll_seconds: float = 300.0,
    fetch_fn=None,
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
