# System Architecture & Design Decisions

## 1. Four-Layer Architecture

```mermaid
flowchart LR
  D["Data Layer\nYahoo 5m / Angel One / nse-live"] --> G["Guard & Signal Layer\ncore/guards.py + engine/orb_runner.py"]
  K["Optional AI Cone\nKronos/.venv (p10/p50/p90)"] -.-> G
  G --> R["INR Risk & Charges Gate\ncore/charges.py + core/state.py"]
  R --> B["Broker Layer\nPaperBroker (Phase 1-2) / AngelOneBroker (Phase 3)"]
  B --> A["Audit & UI\nlogs/audit-*.jsonl + web/dashboard.py"]
```

## 2. Module Map
- **`core/config.py`**: Loads `config/small_step.json` and enforces Constitution Article I–III bounds at startup.
- **`core/charges.py`**: Computes NSE intraday MIS equity statutory fees (brokerage, 0.025% sell-side STT, NSE txn 0.00297%, SEBI 0.0001%, stamp duty 0.003% buy-side, 18% GST) and net R:R.
- **`core/guards.py`**: `.NS`/`.BO` preservation, exact `Decimal` `₹0.05` tick rounding, T2T (`BE`/`BZ`) & circuit-limit filter, stale-quote (`>10s`) rejection, deterministic `clientOrderId`.
- **`core/state.py`**: Atomic (`tmp` + `os.replace`) daily persistence (`state/daily-YYYY-MM-DD.json`) tracking `trades_today`, `realized_pnl`, `net_realized_pnl`, `open_risk_inr`, and `position_details`.
- **`core/audit.py`**: Append-only JSONL audit trail (`logs/audit-YYYY-MM-DD.jsonl`) in UTC + IST.
- **`adapters/paper_broker.py`**: Idempotent bracket order simulator, partial-fill SL/target qty recalculation, `check_exits()` (`EXIT_STOP` / `EXIT_TARGET`), `reconcile()`, and `flatten_all()`.
- **`adapters/angel_broker.py` & `angel_scrip.py`**: Stdlib RFC 6238 TOTP auth, `OpenAPIScripMaster.json` cache, `get_candle_data()`, `reconcile()`, and dual-locked `place_order()`.
- **`engine/orb_runner.py` & `paper_loop.py` & `cloud_runner.py`**: ORB evaluation pipeline, 5-min bar-close loop with per-symbol error isolation, and headless GitHub Actions entrypoint.
- **`web/dashboard.py` & `index.html`**: Stdlib `ThreadingHTTPServer` + Pro Trading Terminal UI (`http://127.0.0.1:8765`).

## 3. Key Architecture Decisions (ADRs)
1. **Why 100% Python stdlib for core?** Zero install friction on local Windows, GitHub Actions Ubuntu runners, or any Linux VM; deterministic startup in `<100ms`; zero supply-chain bloat.
2. **Why `Decimal` step-division for `round_tick()`?** `Decimal.quantize(Decimal("0.05"))` only sets 2 decimal places (`0.01`), NOT multiples of `0.05`. Exact `(d / tick).quantize(1) * tick` guarantees exchange-valid `₹0.05` ticks.
3. **Why GitHub Actions `09:15 IST` (`03:45 UTC`) cron?** Free-tier GitHub `schedule` triggers experience 5–15 min queue jitter; starting at `09:15 IST` buffers the queue so the runner is active before the `09:30–09:35 IST` ORB window closes.
4. **Why separate `Kronos/.venv`?** Keeps `torch` (~2 GB) isolated from the trading core; if `Kronos/.venv` is absent, `kronos_cone.py` degrades gracefully without blocking trades.
