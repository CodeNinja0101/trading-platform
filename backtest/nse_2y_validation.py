"""2-Year Historical Nifty 500 Validation (730d 60m + 2y 1d + Regime + ATR14 + NR7 + BE2 + Top-15 RVOL + Monte Carlo + DSR)."""

import json
import pathlib
import random
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from adapters.universe_scanner import fetch_nifty500_symbols
from core.charges import calculate_intraday_charges
from core.guards import round_tick
from core.metrics import evaluate_trades
from core.regime import compute_atr, compute_market_regime, is_nr7

IST_OFFSET = timedelta(hours=5, minutes=30)
CACHE_DIR = pathlib.Path(__file__).resolve().parent.parent / "state" / "hist_cache"


def _fetch_yahoo_chart(symbol: str, interval: str, rng: str) -> Dict[str, List[Dict[str, Any]]]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    safe = symbol.replace("^", "_IDX_").replace(".", "_")
    cpath = CACHE_DIR / f"{safe}_{interval}_{rng}.json"
    if cpath.exists():
        return json.loads(cpath.read_text(encoding="utf-8"))

    qsym = urllib.parse.quote(symbol)
    url = f"https://query2.finance.yahoo.com/v8/finance/chart/{qsym}?range={rng}&interval={interval}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    doc = json.loads(urllib.request.urlopen(req, timeout=20).read().decode("utf-8"))
    res = doc["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    days: Dict[str, List[Dict[str, Any]]] = {}
    for t, o, h, l, c, v in zip(
        res.get("timestamp", []), q["open"], q["high"], q["low"], q["close"], q["volume"]
    ):
        if None in (o, h, l, c):
            continue
        ist_dt = datetime.fromtimestamp(int(t), tz=timezone.utc) + IST_OFFSET
        mins = ist_dt.hour * 60 + ist_dt.minute
        if interval == "1d" or (555 <= mins < 930):
            d_str = ist_dt.date().isoformat()
            days.setdefault(d_str, []).append({
                "mins": mins, "o": float(o), "h": float(h), "l": float(l), "c": float(c), "v": float(v or 0.0)
            })
    if interval == "60m":
        days = {d: bars for d, bars in days.items() if len(bars) >= 5}
    cpath.write_text(json.dumps(days), encoding="utf-8")
    return days


def monte_carlo_bootstrap(
    trade_pnls: List[float],
    initial_capital: float = 50000.0,
    iterations: int = 1000,
    seed: int = 42,
) -> Dict[str, float]:
    """Bootstrap resample trade PnLs to estimate 5th-pct return, 95th-pct Max DD, and prob of profit."""
    if not trade_pnls:
        return {"p5_net_inr": 0.0, "p50_net_inr": 0.0, "p95_max_dd_pct": 0.0, "prob_profit_pct": 0.0}
    rng = random.Random(seed)
    n = len(trade_pnls)
    finals: List[float] = []
    dds: List[float] = []
    for _ in range(iterations):
        eq = initial_capital
        peak = initial_capital
        max_dd = 0.0
        for _ in range(n):
            eq += trade_pnls[rng.randrange(n)]
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak if peak > 0 else 0.0
            if dd > max_dd:
                max_dd = dd
        finals.append(eq - initial_capital)
        dds.append(max_dd * 100.0)
    finals.sort()
    dds.sort()
    p5_idx = max(0, int(0.05 * iterations) - 1)
    p50_idx = int(0.50 * iterations)
    p95_idx = min(iterations - 1, int(0.95 * iterations))
    prob_profit = 100.0 * sum(1 for x in finals if x > 0) / iterations
    return {
        "p5_net_inr": round(finals[p5_idx], 2),
        "p50_net_inr": round(finals[p50_idx], 2),
        "p95_max_dd_pct": round(dds[p95_idx], 2),
        "prob_profit_pct": round(prob_profit, 2),
    }


def simulate_2y_universe(
    intraday: Dict[str, Dict[str, List[Dict[str, Any]]]],
    daily_map: Dict[str, Dict[str, List[Dict[str, Any]]]],
    nifty_daily: Dict[str, List[Dict[str, Any]]],
    vix_daily: Dict[str, List[Dict[str, Any]]],
    allow_short: bool = True,
    min_rvol: float = 1.5,
    top_n: int = 15,
    max_trades_per_day: int = 3,
    use_regime: bool = False,
    use_nr7: bool = False,
    use_atr_stop: bool = False,
    atr_mult: float = 0.5,
    use_be2: bool = False,
    slippage_per_side: float = 0.0002,
    target_r: float = 2.0,
    n_trials: int = 1,
) -> Dict[str, Any]:
    """Replay 2-year 60m ORB across Nifty 500 universe with dynamic Top-N RVOL & causal daily features."""
    all_dates = sorted({d for days in intraday.values() for d in days.keys()})
    nifty_dates = sorted(nifty_daily.keys())
    vix_dates = sorted(vix_daily.keys())
    if nifty_dates:
        start_d = nifty_dates[min(50, len(nifty_dates) - 1)]
        all_dates = [d for d in all_dates if d >= start_d]

    # Precompute causal daily history index per symbol
    sym_daily_dates = {s: sorted(dmap.keys()) for s, dmap in daily_map.items()}
    or_vol_hist: Dict[str, List[float]] = {s: [] for s in intraday}
    pnls: List[float] = []

    for d in all_dates:
        # Causal regime from yesterday's Nifty & VIX close
        regime = None
        if use_regime:
            n_hist = [nifty_daily[x][0] for x in nifty_dates if x < d]
            v_hist = [vix_daily[x][0] for x in vix_dates if x < d]
            regime = compute_market_regime(n_hist, v_hist)

        # Rank symbols by opening RVOL on date d
        candidates: List[Tuple[float, str]] = []
        for sym, days in intraday.items():
            if d not in days:
                continue
            bars = days[d]
            or_vol = float(bars[0]["v"]) if float(bars[0]["v"]) > 0 else float(bars[1]["v"])
            hist = or_vol_hist[sym]
            valid = [v for v in hist[-10:] if v > 0]
            rvol = (or_vol / (sum(valid) / len(valid))) if len(valid) >= 5 else 1.0
            if or_vol > 0:
                hist.append(or_vol)
            if bars[0]["c"] >= 50.0 and rvol >= min_rvol:
                candidates.append((rvol, sym))

        candidates.sort(reverse=True)
        day_trades = 0

        for _, sym in candidates[:top_n]:
            if day_trades >= max_trades_per_day:
                break
            bars = intraday[sym][d]
            if len(bars) < 3:
                continue

            # Causal daily bars (< d) for NR7 & ATR(14)
            d_hist: List[Dict[str, Any]] = []
            if sym in daily_map and (use_nr7 or use_atr_stop):
                d_hist = [daily_map[sym][x][0] for x in sym_daily_dates[sym] if x < d]
            if use_nr7 and not is_nr7(d_hist):
                continue

            or_high = bars[0]["h"]
            or_low = bars[0]["l"]
            or_mid = round_tick((or_high + or_low) / 2.0, 0.05, "nearest")
            atr14 = compute_atr(d_hist, period=14) if (use_atr_stop and d_hist) else None

            for idx in range(1, len(bars) - 1):
                b = bars[idx]
                if b["mins"] > 870:
                    break
                side = None
                if b["c"] > or_high:
                    side = "BUY"
                elif allow_short and b["c"] < or_low:
                    side = "SELL"
                if side is None:
                    continue
                if regime is not None:
                    if side == "BUY" and not regime["allow_long"]:
                        continue
                    if side == "SELL" and not regime["allow_short"]:
                        continue

                raw_entry = bars[idx + 1]["o"]
                if side == "BUY":
                    entry = round_tick(raw_entry * (1.0 + slippage_per_side), 0.05, "up")
                    raw_stop = min(or_mid, entry - atr14 * atr_mult) if atr14 else or_mid
                    stop = round_tick(raw_stop, 0.05, "down")
                    if stop >= entry:
                        break
                    risk_ps = entry - stop
                    target = round_tick(entry + target_r * risk_ps, 0.05, "up")
                else:
                    entry = round_tick(raw_entry * (1.0 - slippage_per_side), 0.05, "down")
                    raw_stop = max(or_mid, entry + atr14 * atr_mult) if atr14 else or_mid
                    stop = round_tick(raw_stop, 0.05, "up")
                    if stop <= entry:
                        break
                    risk_ps = stop - entry
                    target = round_tick(entry - target_r * risk_ps, 0.05, "down")

                qty = min(int(500.0 // risk_ps), int(25000.0 // entry))
                if qty <= 0 or qty * entry < 500.0:
                    break

                exit_price = bars[-1]["c"]
                cur_stop = stop
                for j in range(idx + 1, len(bars)):
                    bj = bars[j]
                    if bj["mins"] >= 915:
                        exit_price = bj["c"]
                        break
                    if side == "BUY":
                        if bj["l"] <= cur_stop:
                            exit_price = min(cur_stop, bj["o"]) * (1.0 - slippage_per_side)
                            break
                        if bj["h"] >= target:
                            exit_price = target * (1.0 - slippage_per_side)
                            break
                        if use_be2 and bj["h"] >= entry + risk_ps and cur_stop < entry:
                            cur_stop = entry
                    else:
                        if bj["h"] >= cur_stop:
                            exit_price = max(cur_stop, bj["o"]) * (1.0 + slippage_per_side)
                            break
                        if bj["l"] <= target:
                            exit_price = target * (1.0 + slippage_per_side)
                            break
                        if use_be2 and bj["l"] <= entry - risk_ps and cur_stop > entry:
                            cur_stop = entry

                gross = (exit_price - entry) * qty if side == "BUY" else (entry - exit_price) * qty
                buy_val = (entry if side == "BUY" else exit_price) * qty
                sell_val = (exit_price if side == "BUY" else entry) * qty
                charges = calculate_intraday_charges(buy_val, sell_val)["total_charges"]
                pnls.append(round(gross - charges, 2))
                day_trades += 1
                break

    metrics = evaluate_trades(pnls, initial_capital=50000.0, n_trials=n_trials)
    metrics["monte_carlo"] = monte_carlo_bootstrap(pnls, initial_capital=50000.0, iterations=1000)
    return metrics


def load_universe_history(max_symbols: int = 100) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    syms = fetch_nifty500_symbols()[:max_symbols]
    intraday: Dict[str, Any] = {}
    daily_map: Dict[str, Any] = {}

    def _load(sym: str):
        return sym, _fetch_yahoo_chart(sym, "60m", "730d"), _fetch_yahoo_chart(sym, "1d", "2y")

    with ThreadPoolExecutor(max_workers=12) as pool:
        futs = [pool.submit(_load, s) for s in syms]
        for f in as_completed(futs):
            try:
                sym, d60, d1 = f.result()
                if len(d60) >= 200:
                    intraday[sym] = d60
                    daily_map[sym] = d1
            except Exception:
                continue

    nifty_daily = _fetch_yahoo_chart("^NSEI", "1d", "2y")
    vix_daily = _fetch_yahoo_chart("^INDIAVIX", "1d", "2y")
    return intraday, daily_map, nifty_daily, vix_daily


def main() -> None:
    intraday, daily_map, nifty_daily, vix_daily = load_universe_history(max_symbols=100)
    print(f"Loaded 2Y history for {len(intraday)} Nifty 500 symbols.")
    configs = [
        ("1_two_sided_rvol1.5_base", {"use_regime": False, "use_nr7": False, "use_atr_stop": False, "use_be2": False}),
        ("2_plus_regime", {"use_regime": True, "use_nr7": False, "use_atr_stop": False, "use_be2": False}),
        ("3_plus_regime_be2", {"use_regime": True, "use_nr7": False, "use_atr_stop": False, "use_be2": True}),
        ("4_plus_regime_atr_be2", {"use_regime": True, "use_nr7": False, "use_atr_stop": True, "use_be2": True}),
        ("5_full_with_nr7", {"use_regime": True, "use_nr7": True, "use_atr_stop": True, "use_be2": True}),
    ]
    for name, kw in configs:
        res = simulate_2y_universe(intraday, daily_map, nifty_daily, vix_daily, n_trials=len(configs), **kw)
        print(name, json.dumps(res))


if __name__ == "__main__":
    main()
