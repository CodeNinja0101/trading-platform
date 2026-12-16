# Spec 001: Phase 1 — Paper-Only NSE Intraday ORB Platform

## User Stories
1. **Risk Configuration (`core/config.py`, `config/small_step.json`)**: Load Small-Step Starter defaults (`₹50,000` budget, `₹500` max loss/trade, `₹1,500` daily max loss, `₹25,000` max order, `₹500` min order, IST `09:15–15:30`, `no_entries_before: 09:30`, `no_entries_after: 15:00`, `flat_by: 15:15`, `tick_size: 0.05`, `paper: true`, `ENABLE_LIVE_TRADING=false`).
2. **Net-of-Charges R:R (`core/charges.py`)**: Compute exact NSE intraday MIS equity charges (brokerage, STT 0.025% sell-side, NSE transaction charges, SEBI turnover fee, stamp duty 0.003% buy-side, 18% GST) and verify net `reward_risk >= 1.5`.
3. **NSE & Execution Guards (`core/guards.py`)**:
   - Preserve `.NS`/`.BO` tickers.
   - Reject `BE`/`BZ` (T2T) series for MIS.
   - Block entries within 1.5% of upper/lower circuit limits.
   - Reject live quotes older than `10s`.
   - Round entry/stop/target to `₹0.05` tick size.
   - Generate deterministic `clientOrderId` (`{date}-{symbol}-{setup}-{bar}`) for idempotency.
4. **Data Adapter (`adapters/nse_data.py`)**: Normalize `nse-live` / `nse-bhavcopy` payloads and support 100% offline fixture replay.
5. **Paper Broker (`adapters/paper_broker.py`)**: Simulate order submission, partial fills (dynamically recalculating SL/target qty to filled qty), `15:15 IST` auto-flatten, and broker-truth reconciliation (`positions` & `open_orders`).
6. **Optional AI Cone (`adapters/kronos_cone.py`)**: Subprocess bridge to `../Kronos/.venv` on strictly closed bars (`t + interval <= now`) returning probabilistic price/volatility cones alongside `day-trader-skill` Time Machine.
7. **Immutable Audit Log (`core/audit.py`)**: Append-only `logs/audit-YYYY-MM-DD.jsonl` recording every scan, forecast, risk verdict (`PASS`/`BLOCK`), order, and fill.

## Acceptance Criteria
- `config/small_step.json` validates against Constitution Article I–III.
- `core/charges.py` matches NSE MIS fee structure and blocks trades whose net R:R drops below `1.5`.
- `core/guards.py` blocks stale ticks (`>10s`), T2T (`BE`/`BZ`), near-circuit stocks, and duplicate `clientOrderId`s.
- `adapters/paper_broker.py` handles partial fills, recalculates SL qty, reconciles positions, and flattens by `15:15 IST`.
- All unit and offline replay tests in `tests/` pass with zero network calls.
