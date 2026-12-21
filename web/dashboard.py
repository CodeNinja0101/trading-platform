"""Stdlib HTTP dashboard serving status, daily INR risk meter, paper ORB check, 5-min loop, and JSONL audit logs."""

import json
import os
import re
import threading
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from adapters.paper_broker import PaperBroker
from adapters.universe_scanner import compute_opening_rvol
from core.audit import AuditLogger
from core.charges import net_reward_risk
from core.config import load_config
from core.guards import make_client_order_id, normalize_ticker, round_tick
from core.state import DailyState, ist_date_str
from engine.orb_runner import evaluate_and_execute_orb
from engine.paper_loop import run_paper_loop


def fetch_yahoo_5m(symbol: str) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Fetch 15d 5-min bars from Yahoo Finance to return today's bars + opening RVOL."""
    url = f"https://query2.finance.yahoo.com/v8/finance/chart/{symbol}?range=15d&interval=5m"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    doc = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
    res = doc["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    ist_off = timedelta(hours=5, minutes=30)
    by_day: Dict[str, List[Dict[str, Any]]] = {}
    for t, o, h, l, c, v in zip(res["timestamp"], q["open"], q["high"], q["low"], q["close"], q["volume"]):
        if None in (o, h, l, c):
            continue
        d_str = (datetime.fromtimestamp(int(t), tz=timezone.utc) + ist_off).date().isoformat()
        by_day.setdefault(d_str, []).append({"t": t, "o": o, "h": h, "l": l, "c": c, "v": v or 0})

    days = sorted(by_day.keys())
    today_bars = by_day[days[-1]] if days else []
    prev_or_vols = [sum(float(b["v"]) for b in by_day[d][:3]) for d in days[:-1] if len(by_day[d]) >= 3]
    rvol = compute_opening_rvol(today_bars[:3], prev_or_vols) if len(today_bars) >= 3 else None

    now_utc = datetime.now(timezone.utc)
    quote: Dict[str, Any] = {
        "symbol": symbol,
        "ltp": today_bars[-1]["c"] if today_bars else 0.0,
        "series": "EQ",
        "ts_utc": now_utc,
    }
    if rvol is not None:
        quote["rvol"] = rvol
    return today_bars, quote


def fetch_yahoo_index(symbol: str) -> Dict[str, Any]:
    """Fetch latest index level and % change from Yahoo Finance."""
    url = f"https://query2.finance.yahoo.com/v8/finance/chart/{symbol}?range=1d&interval=5m"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    doc = json.loads(urllib.request.urlopen(req, timeout=10).read().decode("utf-8"))
    meta = doc["chart"]["result"][0]["meta"]
    price = float(meta.get("regularMarketPrice") or 0.0)
    prev = float(meta.get("chartPreviousClose") or meta.get("previousClose") or price or 1.0)
    chg_pct = round(((price - prev) / prev) * 100.0, 2) if prev else 0.0
    return {"price": round(price, 2), "change_pct": chg_pct}


def fetch_market_context() -> Dict[str, Any]:
    """Fetch Nifty 50 and India VIX snapshot."""
    out: Dict[str, Any] = {"nifty50": None, "india_vix": None}
    for key, ysym in (("nifty50", "%5ENSEI"), ("india_vix", "%5EINDIAVIX")):
        try:
            out[key] = fetch_yahoo_index(ysym)
        except Exception as exc:
            out[key] = {"error": str(exc)}
    return out


def read_audit_tail(log_dir: str = "logs", date_str: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    d = date_str or ist_date_str()
    path = os.path.join(log_dir, f"audit-{d}.jsonl")
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        lines = [ln.strip() for ln in f if ln.strip()]
    return [json.loads(ln) for ln in lines[-limit:]][::-1]


class LoopManager:
    """Thread-safe controller for the background 5-minute paper trading loop."""

    def __init__(self, config_path: str, state_dir: str, log_dir: str, fetch_fn):
        self.config_path = config_path
        self.state_dir = state_dir
        self.log_dir = log_dir
        self.fetch_fn = fetch_fn
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.symbols: List[str] = ["RELIANCE.NS", "TCS.NS", "LT.NS", "INFY.NS", "HDFCBANK.NS"]
        self.last_events: List[Dict[str, Any]] = []

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, symbols: List[str], poll_seconds: float = 300.0) -> Dict[str, Any]:
        with self._lock:
            if self.is_running():
                return {"running": True, "symbols": self.symbols, "message": "already running"}
            clean_syms = [s.strip().upper() for s in symbols if s.strip()]
            if not clean_syms:
                clean_syms = list(self.symbols)
            self.symbols = clean_syms
            self._stop_event.clear()

            def _runner() -> None:
                cfg = load_config(self.config_path)
                audit = AuditLogger(log_dir=self.log_dir)
                ds = DailyState(state_dir=self.state_dir)
                broker = PaperBroker(initial_cash=cfg["budget"], audit=audit)
                for sym, pos in (ds.data.get("position_details") or {}).items():
                    broker.positions[sym] = dict(pos)
                    broker.cash = round(broker.cash - pos["qty"] * pos["avg_price"], 2)

                def _fetch(sym: str, _now: datetime):
                    return self.fetch_fn(sym)

                def _sleep(sec: float) -> None:
                    self._stop_event.wait(timeout=sec)

                def _wrapped_run() -> None:
                    while not self._stop_event.is_set():
                        try:
                            ev = run_paper_loop(
                                self.symbols,
                                cfg,
                                _fetch,
                                broker,
                                ds,
                                audit=audit,
                                sleep_fn=lambda _: None,
                                poll_seconds=0.0,
                                max_iterations=1,
                            )
                            self.last_events = (ev + self.last_events)[:25]
                            if any(e.get("event") == "FLATTENED" for e in ev):
                                break
                        except Exception as exc:
                            err_ev = {"time": datetime.now(timezone.utc).strftime("%H:%M"), "status": "LOOP_ERROR", "reason": str(exc)}
                            self.last_events = ([err_ev] + self.last_events)[:25]
                            try:
                                audit.log("LOOP_ERROR", {"error": str(exc)})
                            except Exception:
                                pass
                        # Align to next 5-minute bar close + 2s (or custom poll_seconds)
                        if poll_seconds == 300.0:
                            now_s = datetime.now(timezone.utc)
                            rem = 300 - ((now_s.minute % 5) * 60 + now_s.second) + 2
                            wait_s = rem if rem > 5 else rem + 300
                        else:
                            wait_s = poll_seconds
                        self._stop_event.wait(timeout=wait_s)

                _wrapped_run()

            self._thread = threading.Thread(target=_runner, daemon=True)
            self._thread.start()
            return {"running": True, "symbols": self.symbols, "message": "started"}

    def stop(self) -> Dict[str, Any]:
        with self._lock:
            self._stop_event.set()
            return {"running": False, "symbols": self.symbols, "message": "stop requested"}

    def snapshot(self) -> Dict[str, Any]:
        return {
            "running": self.is_running(),
            "symbols": self.symbols,
            "last_events": self.last_events[:10],
        }


def build_status(
    config_path: str = "config/small_step.json",
    state_dir: str = "state",
    log_dir: str = "logs",
    loop_mgr: Optional[LoopManager] = None,
) -> Dict[str, Any]:
    cfg = load_config(config_path)
    ds = DailyState(state_dir=state_dir)
    return {
        "mode": "PAPER" if cfg.get("paper", True) else "LIVE",
        "enable_live_trading": os.environ.get("ENABLE_LIVE_TRADING") == "true",
        "config": {
            "budget": cfg["budget"],
            "max_order_inr": cfg["max_order_inr"],
            "max_loss_per_trade_inr": cfg["max_loss_per_trade_inr"],
            "max_daily_loss_inr": cfg["max_daily_loss_inr"],
            "max_trades_per_day": cfg["max_trades_per_day"],
            "min_reward_risk_net": cfg["min_reward_risk_net"],
            "no_entries_before": cfg["no_entries_before"],
            "no_entries_after": cfg["no_entries_after"],
            "flat_by": cfg["flat_by"],
            "max_trigger_age_bars": cfg.get("max_trigger_age_bars", 1),
        },
        "daily": ds.data,
        "loop": loop_mgr.snapshot() if loop_mgr else {"running": False, "symbols": [], "last_events": []},
        "audit_tail": read_audit_tail(log_dir=log_dir, date_str=ds.date_str),
    }


def make_handler(
    config_path: str = "config/small_step.json",
    state_dir: str = "state",
    log_dir: str = "logs",
    fetch_fn=fetch_yahoo_5m,
    market_fn=fetch_market_context,
):
    html_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
    loop_mgr = LoopManager(config_path, state_dir, log_dir, fetch_fn)

    def _hydrate_broker(cfg: Dict[str, Any], ds: DailyState, audit: AuditLogger) -> PaperBroker:
        broker = PaperBroker(initial_cash=cfg["budget"], audit=audit)
        for sym, pos in (ds.data.get("position_details") or {}).items():
            broker.positions[sym] = dict(pos)
            broker.cash = round(broker.cash - pos["qty"] * pos["avg_price"], 2)
        return broker

    class DashboardHandler(BaseHTTPRequestHandler):
        def _send_json(self, code: int, obj: Any) -> None:
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path in ("/", "/index.html"):
                with open(html_path, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/api/status":
                st = build_status(config_path, state_dir, log_dir, loop_mgr=loop_mgr)
                details = st["daily"].get("position_details") or {}
                live_pos = []
                total_unrealized = 0.0
                for sym, pos in details.items():
                    ltp = pos["avg_price"]
                    try:
                        _, q = fetch_fn(sym)
                        ltp = float(q["ltp"])
                    except Exception:
                        pass
                    side = pos.get("side", "BUY")
                    upnl = round(((pos["avg_price"] - ltp) if side == "SELL" else (ltp - pos["avg_price"])) * pos["qty"], 2)
                    total_unrealized = round(total_unrealized + upnl, 2)
                    live_pos.append({**pos, "symbol": sym, "ltp": ltp, "unrealized_pnl": upnl})
                st["open_positions"] = live_pos
                st["unrealized_pnl"] = total_unrealized
                self._send_json(200, st)
                return
            if parsed.path == "/api/market":
                self._send_json(200, market_fn())
                return
            self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            try:
                raw_body = self.rfile.read(length).decode("utf-8") or "{}"
                req = json.loads(raw_body)
                if not isinstance(req, dict):
                    raise ValueError("JSON body must be an object")
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
                self._send_json(400, {"status": "ERROR", "reason": "invalid JSON body"})
                return

            if parsed.path == "/api/loop/start":
                raw_syms = req.get("symbols") or loop_mgr.symbols
                if isinstance(raw_syms, str):
                    raw_syms = [s.strip() for s in raw_syms.split(",") if s.strip()]
                poll = float(req.get("poll_seconds", 300.0))
                self._send_json(200, loop_mgr.start(raw_syms, poll_seconds=poll))
                return

            if parsed.path == "/api/loop/stop":
                self._send_json(200, loop_mgr.stop())
                return

            if parsed.path == "/api/paper/buy":
                raw_sym = str(req.get("symbol") or "NESTLEIND.NS").strip().upper()
                if not re.fullmatch(r"[A-Z0-9._&-]{1,24}", raw_sym):
                    self._send_json(400, {"status": "ERROR", "reason": "invalid symbol"})
                    return
                sym = normalize_ticker(raw_sym)
                try:
                    cfg = load_config(config_path)
                    audit = AuditLogger(log_dir=log_dir)
                    ds = DailyState(state_dir=state_dir)
                    broker = _hydrate_broker(cfg, ds, audit)
                    _, quote = fetch_fn(sym)
                    tick = cfg.get("tick_size", 0.05)
                    entry = round_tick(float(quote["ltp"]), tick, "nearest")
                    stop = round_tick(entry * 0.99, tick, "down")
                    target = round_tick(entry + 2.0 * (entry - stop), tick, "up")
                    risk_ps = entry - stop
                    qty = min(int(cfg["max_loss_per_trade_inr"] // risk_ps), int(cfg["max_order_inr"] // entry))
                    if qty <= 0 or qty * entry < cfg["min_order_inr"]:
                        self._send_json(200, {"status": "BLOCK", "reason": "qty 0 under INR limits"})
                        return
                    rr = net_reward_risk(entry, stop, target, qty, min_rr_net=cfg.get("min_reward_risk_net", 1.5))
                    ok_day, day_why = ds.can_take_trade(rr["net_risk"], int(cfg["max_trades_per_day"]), float(cfg["max_daily_loss_inr"]))
                    if not ok_day:
                        self._send_json(200, {"status": "BLOCK", "reason": day_why})
                        return
                    cid = make_client_order_id(ds.date_str, sym, "paper_test", ds.data["trades_today"] + 1)
                    order = broker.submit_bracket_order(cid, sym, qty, entry, stop, target)
                    ds.record_entry(sym, qty, rr["net_risk"])
                    ds.data.setdefault("position_details", {})[sym] = broker.positions[sym]
                    ds.save()
                    self._send_json(200, {"status": "PASS", "order": order, "net_rr": rr})
                except Exception as exc:
                    self._send_json(500, {"status": "ERROR", "reason": str(exc)})
                return

            if parsed.path == "/api/paper/flatten":
                try:
                    cfg = load_config(config_path)
                    audit = AuditLogger(log_dir=log_dir)
                    ds = DailyState(state_dir=state_dir)
                    broker = _hydrate_broker(cfg, ds, audit)
                    prices = {}
                    for sym in list(broker.positions):
                        _, q = fetch_fn(sym)
                        prices[sym] = float(q["ltp"])
                    closed = broker.flatten_all(prices)
                    ds.record_flatten(closed)
                    ds.data["position_details"] = {}
                    ds.save()
                    self._send_json(200, {"status": "FLATTENED", "closed": closed})
                except Exception as exc:
                    self._send_json(500, {"status": "ERROR", "reason": str(exc)})
                return

            if parsed.path != "/api/dryrun":
                self._send_json(404, {"error": "not found"})
                return

            sym = str(req.get("symbol") or "RELIANCE.NS").strip().upper()
            if not re.fullmatch(r"[A-Z0-9._&-]{1,24}", sym):
                self._send_json(400, {"status": "ERROR", "reason": "invalid symbol"})
                return
            try:
                cfg = load_config(config_path)
                audit = AuditLogger(log_dir=log_dir)
                ds = DailyState(state_dir=state_dir)
                broker = PaperBroker(initial_cash=cfg["budget"], audit=audit)
                bars, quote = fetch_fn(sym)
                now_utc = datetime.now(timezone.utc)
                res = evaluate_and_execute_orb(sym, bars, quote, cfg, broker, dict(ds.data["positions"]), now_utc, audit=audit)
                self._send_json(200, res)
            except Exception as exc:
                self._send_json(500, {"status": "ERROR", "reason": str(exc)})

    return DashboardHandler


def main() -> None:
    port = int(os.environ.get("PORT", "8765"))
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler())
    print(f"Indian Trading Platform dashboard running at http://127.0.0.1:{port}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
