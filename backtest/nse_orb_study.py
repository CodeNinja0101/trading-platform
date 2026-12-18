"""60-day empirical NSE 5-min ORB study comparing Baseline vs RVOL + Two-Sided MIS + Slippage + DSR."""

import json
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from core.charges import calculate_intraday_charges
from core.guards import round_tick
from core.metrics import evaluate_trades

IST_OFFSET = timedelta(hours=5, minutes=30)
DEFAULT_BASKET = [
    "RELIANCE.NS", "TCS.NS", "LT.NS", "INFY.NS", "HDFCBANK.NS",
    "ICICIBANK.NS", "SBIN.NS", "AXISBANK.NS", "SUNPHARMA.NS", "TATASTEEL.NS",
]


def fetch_60d_5m(symbol: str) -> Dict[str, List[Dict[str, Any]]]:
    """Fetch 60 days of 5-minute bars from Yahoo Finance grouped by IST date."""
    url = f"https://query2.finance.yahoo.com/v8/finance/chart/{symbol}?range=60d&interval=5m"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    doc = json.loads(urllib.request.urlopen(req, timeout=20).read().decode("utf-8"))
    res = doc["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    days: Dict[str, List[Dict[str, Any]]] = {}
    for t, o, h, l, c, v in zip(res["timestamp"], q["open"], q["high"], q["low"], q["close"], q["volume"]):
        if None in (o, h, l, c):
            continue
        ist_dt = datetime.fromtimestamp(int(t), tz=timezone.utc) + IST_OFFSET
        mins = ist_dt.hour * 60 + ist_dt.minute
        if 555 <= mins < 930:  # 09:15 to 15:30 IST
            d_str = ist_dt.date().isoformat()
            days.setdefault(d_str, []).append({
                "mins": mins, "o": float(o), "h": float(h), "l": float(l), "c": float(c), "v": float(v or 0.0)
            })
    return {d: bars for d, bars in days.items() if len(bars) >= 60}


def simulate_orb_basket(
    data: Dict[str, Dict[str, List[Dict[str, Any]]]],
    allow_short: bool = False,
    min_rvol: float = 0.0,
    slippage_per_side: float = 0.0002,
    or_bars: int = 3,
    target_r: float = 2.0,
    n_trials: int = 4,
) -> Dict[str, Any]:
    """Replay 5m ORB across all symbols/days with exact MIS charges and slippage."""
    pnls: List[float] = []
    for sym, days in data.items():
        sorted_dates = sorted(days.keys())
        or_vols: List[float] = []
        for d in sorted_dates:
            bars = days[d]
            or_vol = sum(b["v"] for b in bars[:or_bars])
            rvol = (or_vol / (sum(or_vols[-10:]) / len(or_vols[-10:]))) if len(or_vols) >= 5 and sum(or_vols[-10:]) > 0 else 1.0
            or_vols.append(or_vol)
            if rvol < min_rvol:
                continue

            or_high = max(b["h"] for b in bars[:or_bars])
            or_low = min(b["l"] for b in bars[:or_bars])
            or_mid = round_tick((or_high + or_low) / 2.0, 0.05, "nearest")

            # First breakout bar between 09:30 (mins=570) and 14:30 (mins=870)
            for idx in range(or_bars, len(bars) - 1):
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

                raw_entry = bars[idx + 1]["o"]
                if side == "BUY":
                    entry = round_tick(raw_entry * (1.0 + slippage_per_side), 0.05, "up")
                    stop = round_tick(or_mid, 0.05, "down")
                    if stop >= entry:
                        break
                    risk_ps = entry - stop
                    target = round_tick(entry + target_r * risk_ps, 0.05, "up")
                else:
                    entry = round_tick(raw_entry * (1.0 - slippage_per_side), 0.05, "down")
                    stop = round_tick(or_mid, 0.05, "up")
                    if stop <= entry:
                        break
                    risk_ps = stop - entry
                    target = round_tick(entry - target_r * risk_ps, 0.05, "down")

                qty = min(int(500.0 // risk_ps), int(25000.0 // entry))
                if qty <= 0 or qty * entry < 500.0:
                    break

                # Walk forward bar-by-bar to 15:15 IST (mins=915), stop-first conservative rule
                exit_price = bars[-1]["c"]
                for j in range(idx + 1, len(bars)):
                    bj = bars[j]
                    if bj["mins"] >= 915:
                        exit_price = bj["c"]
                        break
                    if side == "BUY":
                        if bj["l"] <= stop:
                            exit_price = min(stop, bj["o"]) * (1.0 - slippage_per_side)
                            break
                        if bj["h"] >= target:
                            exit_price = target * (1.0 - slippage_per_side)
                            break
                    else:
                        if bj["h"] >= stop:
                            exit_price = max(stop, bj["o"]) * (1.0 + slippage_per_side)
                            break
                        if bj["l"] <= target:
                            exit_price = target * (1.0 + slippage_per_side)
                            break

                gross = (exit_price - entry) * qty if side == "BUY" else (entry - exit_price) * qty
                buy_val = (entry if side == "BUY" else exit_price) * qty
                sell_val = (exit_price if side == "BUY" else entry) * qty
                charges = calculate_intraday_charges(buy_val, sell_val)["total_charges"]
                pnls.append(round(gross - charges, 2))
                break  # max 1 trade/symbol/day

    return evaluate_trades(pnls, initial_capital=50000.0, n_trials=n_trials)


def main() -> None:
    data = {sym: fetch_60d_5m(sym) for sym in DEFAULT_BASKET}
    configs = [
        ("1_long_only_base", {"allow_short": False, "min_rvol": 0.0}),
        ("2_long_only_rvol1.5", {"allow_short": False, "min_rvol": 1.5}),
        ("3_two_sided_base", {"allow_short": True, "min_rvol": 0.0}),
        ("4_two_sided_rvol1.5", {"allow_short": True, "min_rvol": 1.5}),
    ]
    for name, kw in configs:
        res = simulate_orb_basket(data, n_trials=len(configs), **kw)
        print(name, json.dumps(res))


if __name__ == "__main__":
    main()
