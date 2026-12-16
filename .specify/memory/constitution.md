# Constitution: indian-trading-platform

## I. Capital & Risk Management
- **Base Capital:** ₹50,000 (Small-Step Starter tier).
- **Position Limits:**
  - Max Order Value: ₹25,000.
  - Min Order Value: ₹500.
  - Max Trades/Day: 3.
- **Loss Limits:**
  - Max Loss Per Trade: ₹500.
  - Max Daily Loss: ₹1,500.
- **Reward/Risk Ratio:** Minimum 1.5 **net** of Indian charges (STT, brokerage, exchange txn, SEBI fee, stamp duty, 18% GST).
- **Escalation Rule:** Upgrade to ₹1,00,000 capital / ₹1,000 per-trade / ₹3,000 daily limits only after ≥20 verified paper trades with positive net expectancy and zero risk-gate bypasses.

## II. Brokerage & Execution Strategy
- **Phase 1:** Paper-only simulator (`paper: true`, zero real-money network calls).
- **Phase 2:** Angel One SmartAPI adapter.
  - **Hard Lock:** `ENABLE_LIVE_TRADING=false` must be enforced by default; separate paper vs live credential files.
  - **Human-in-the-Loop:** Live execution always requires explicit human confirmation.

## III. Market Sessions & Guardrails
- **Tickers:** Preserve `.NS` / `.BO` suffixes everywhere.
- **Session Window:** IST `09:15 – 15:30`.
- **Trading Windows:**
  - `no_entries_before`: `09:30 IST`
  - `no_entries_after`: `15:00 IST`
  - `flat_by`: `15:15 IST` (ahead of broker MIS auto-square-off).
- **Exclusions:** Block NSE holidays, T2T (`BE`/`BZ`) series for MIS, symbols within 1.5% of upper/lower circuit limits, and round all prices to `₹0.05` tick size.

## IV. Data Integrity & AI Models
- **Quote Source:** Live execution uses `nse-live` / broker quotes only; never delayed Yahoo Finance.
- **Staleness:** Quotes older than `10s` are rejected for live entry/exit.
- **Corporate Actions:** Check `nse-bhavcopy` corporate actions before using historical bars.
- **AI Execution:** `Kronos` runs in an isolated `.venv` on strictly closed bars (`t + interval <= now`) as an optional confirmation/volatility cone alongside `day-trader-skill`'s Time Machine.

## V. Order Lifecycle & Risk Controls
- **Idempotency:** Deterministic `clientOrderId` (`{date}-{symbol}-{setup}-{bar}`) prevents duplicate orders on retries/restarts.
- **SL/Target Protection:** Every entry requires a stop-loss (`require_stop: true`); partial fills dynamically recalculate SL/target quantities to match filled qty.
- **Reconciliation:** Broker-truth position & open-order reconciliation must pass before any new entry.

## VI. Audit & Reconciliation
- **Logging:** Immutable append-only JSONL audit log (`logs/audit-YYYY-MM-DD.jsonl`) recording every scan, forecast, risk verdict (`PASS`/`BLOCK`), order, and fill.
- **Offline Testability:** 100% offline replay capability using saved fixtures and Bhavcopy/5m snapshots.

## VII. Testing & Verification
- **Paper Trading:** Mandatory verification of ≥20 paper trades before live capital escalation.
- **Regression Gate:** All unit, failure-mode, and offline replay tests must pass before any deployment or live toggle.
