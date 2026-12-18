"""5-minute Live-Engine Replay (PaperBroker + evaluate_and_execute_orb) & 2-Year Angel One 5m Validator."""

import argparse
import json
import os
import pathlib
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from adapters.angel_history import fetch_2y_5m_angel
from adapters.paper_broker import PaperBroker
from adapters.universe_scanner import compute_opening_rvol, fetch_nifty500_symbols
from backtest.nse_2y_validation import _fetch_yahoo_chart, monte_carlo_bootstrap
from core.config import load_config
from core.metrics import evaluate_trades
from core.regime import compute_market_regime
from engine.orb_runner import evaluate_and_execute_orb

IST_OFFSET = timedelta(hours=5, minutes=30)
CACHE_DIR = pathlib.Path(__file__).resolve().parent.parent / "state" / "hist_cache"


def fetch_60d_5m_cached(symbol: str) -> Dict[str, List[Dict[str, Any]]]:
    """Fetch 60 days of 5-minute bars with timestamps and local cache."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cpath = CACHE_DIR / f"{symbol.replace('.', '_')}_5m_60d.json"
    if cpath.exists():
        return json.loads(cpath.read_text(encoding="utf-8"))

    qsym = urllib.parse.quote(symbol)
    url = f"https://query2.finance.yahoo.com/v8/finance/chart/{qsym}?range=60d&interval=5m"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    doc = json.loads(urllib.request.urlopen(req, timeout=20).read().decode("utf-8"))
    res = doc["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    days: Dict[str, List[Dict[str, Any]]] = {}
    for t, o, h, l, c, v in zip(res.get("timestamp", []), q["open"], q["high"], q["low"], q["close"], q["volume"]):
        if None in (o, h, l, c):
            continue
        ist_dt = datetime.fromtimestamp(int(t), tz=timezone.utc) + IST_OFFSET
        mins = ist_dt.hour * 60 + ist_dt.minute
        if 555 <= mins < 930:
            d_str = ist_dt.date().isoformat()
            days.setdefault(d_str, []).append({
                "t": int(t), "mins": mins, "o": float(o), "h": float(h), "l": float(l), "c": float(c), "v": float(v or 0.0)
            })
    days = {d: bars for d, bars in days.items() if len(bars) >= 60}
    cpath.write_text(json.dumps(days), encoding="utf-8")
    return days


def replay_through_live_engine(
    data_5m: Dict[str, Dict[str, List[Dict[str, Any]]]],
    daily_map: Dict[str, Dict[str, List[Dict[str, Any]]]],
    nifty_daily: Dict[str, List[Dict[str, Any]]],
    vix_daily: Dict[str, List[Dict[str, Any]]],
    cfg: Optional[Dict[str, Any]] = None,
    top_n: int = 15,
    use_regime: bool = True,
    n_trials: int = 1,
) -> Dict[str, Any]:
    """Chronological 5-minute replay calling the actual live evaluate_and_execute_orb + PaperBroker."""
    cfg = dict(cfg or load_config())
    # Disable Kronos subprocess during bulk historical replay for speed
    os.environ.setdefault("KRONOS_DISABLE", "1")
    all_dates = sorted({d for days in data_5m.values() for d in days.keys()})
    nifty_dates = sorted(nifty_daily.keys())
    vix_dates = sorted(vix_daily.keys())
    sym_daily_dates = {s: sorted(dmap.keys()) for s, dmap in daily_map.items()}

    or_vol_hist: Dict[str, List[float]] = {s: [] for s in data_5m}
    trade_net_pnls: List[float] = []
    sides = {"BUY": 0, "SELL": 0}
    reasons: Dict[str, int] = {}

    for d in all_dates:
        regime = None
        if use_regime:
            n_hist = [nifty_daily[x][0] for x in nifty_dates if x < d]
            v_hist = [vix_daily[x][0] for x in vix_dates if x < d]
            regime = compute_market_regime(n_hist, v_hist)

        ranked = []
        for sym, days in data_5m.items():
            if d not in days:
                continue
            bars = days[d]
            rvol = compute_opening_rvol(bars[:3], or_vol_hist[sym])
            or_vol = sum(float(b["v"]) for b in bars[:3])
            if or_vol > 0:
                or_vol_hist[sym].append(or_vol)
            if bars[0]["c"] >= 50.0 and rvol >= float(cfg.get("min_rvol", 1.5)):
                ranked.append((rvol, sym))
        ranked.sort(reverse=True)
        day_syms = [s for _, s in ranked[:top_n]]
        if not day_syms:
            continue

        broker = PaperBroker(initial_cash=float(cfg.get("budget", 50000.0)))
        local_positions: Dict[str, int] = {}
        day_trades = 0
        max_trades = int(cfg.get("max_trades_per_day", 3))
        entered_today = set()

        # Build unified bar-close timeline for this trading day
        timestamps = sorted({b["t"] for s in day_syms for b in data_5m[s][d]})
        for ts in timestamps:
            now_utc = datetime.fromtimestamp(ts + 300, tz=timezone.utc)
            # 1. Check exits on open positions
            if broker.positions:
                prices = {}
                for s in list(broker.positions):
                    bar_s = next((b for b in data_5m[s][d] if b["t"] == ts), None)
                    if bar_s:
                        prices[s] = float(bar_s["c"])
                closed = broker.check_exits(prices, now_utc=now_utc)
                for ex in closed:
                    trade_net_pnls.append(ex["net_pnl"])
                    local_positions.pop(ex["symbol"], None)
                    reasons[ex["reason"]] = reasons.get(ex["reason"], 0) + 1

            # 2. Evaluate entries / 15:15 flatten
            for rvol_val, s in ranked[:top_n]:
                if day_trades >= max_trades and s not in broker.positions:
                    continue
                if s in entered_today and s not in broker.positions:
                    continue
                bars_s = data_5m[s][d]
                bar_now = next((b for b in bars_s if b["t"] == ts), None)
                if not bar_now:
                    continue
                quote = {"symbol": s, "ltp": bar_now["c"], "ts_utc": int(now_utc.timestamp()), "series": "EQ", "rvol": rvol_val}
                d_hist = [daily_map[s][x][0] for x in sym_daily_dates.get(s, []) if x < d]
                res = evaluate_and_execute_orb(
                    s, bars_s, quote, cfg, broker, local_positions, now_utc,
                    rvol=rvol_val, daily_bars=d_hist, regime=regime,
                )
                if res["status"] == "PASS":
                    day_trades += 1
                    entered_today.add(s)
                    side = res["order"]["side"]
                    sides[side] = sides.get(side, 0) + 1
                elif res["status"] == "FLATTENED":
                    for ex in res.get("closed", []):
                        trade_net_pnls.append(ex["net_pnl"])
                        local_positions.pop(ex["symbol"], None)
                        reasons[ex["reason"]] = reasons.get(ex["reason"], 0) + 1

        # Ensure EOD flatten if last bar < 15:15
        if broker.positions:
            prices = {s: float(data_5m[s][d][-1]["c"]) for s in broker.positions}
            for ex in broker.flatten_all(prices):
                trade_net_pnls.append(ex["net_pnl"])
                reasons[ex["reason"]] = reasons.get(ex["reason"], 0) + 1

    metrics = evaluate_trades(trade_net_pnls, initial_capital=float(cfg.get("budget", 50000.0)), n_trials=n_trials)
    metrics["sides"] = sides
    metrics["exit_reasons"] = reasons
    metrics["monte_carlo"] = monte_carlo_bootstrap(trade_net_pnls, initial_capital=50000.0, iterations=1000)
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["live-replay", "2y-angel"], default="live-replay")
    parser.add_argument("--symbols", type=int, default=30)
    args = parser.parse_args()

    syms = fetch_nifty500_symbols()[:args.symbols]
    data_5m: Dict[str, Any] = {}
    daily_map: Dict[str, Any] = {}

    if args.mode == "2y-angel":
        for s in syms:
            try:
                data_5m[s] = fetch_2y_5m_angel(s)
                daily_map[s] = _fetch_yahoo_chart(s, "1d", "2y")
            except Exception as exc:
                print(f"Skipping {s}: {exc}")
    else:
        def _load(sym: str):
            return sym, fetch_60d_5m_cached(sym), _fetch_yahoo_chart(sym, "1d", "2y")
        with ThreadPoolExecutor(max_workers=10) as pool:
            for f in as_completed([pool.submit(_load, s) for s in syms]):
                try:
                    sym, d5, d1 = f.result()
                    if d5:
                        data_5m[sym] = d5
                        daily_map[sym] = d1
                except Exception:
                    continue

    nifty_daily = _fetch_yahoo_chart("^NSEI", "1d", "2y")
    vix_daily = _fetch_yahoo_chart("^INDIAVIX", "1d", "2y")
    print(f"Loaded 5m data for {len(data_5m)} symbols (mode={args.mode}).")
    res = replay_through_live_engine(data_5m, daily_map, nifty_daily, vix_daily, n_trials=1)
    print("LIVE_ENGINE_5M_REPLAY:", json.dumps(res))


if __name__ == "__main__":
    main()
