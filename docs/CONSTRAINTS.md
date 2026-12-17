# Engineering & Safety Constraints

> **Non-negotiable invariants for a real-money Indian equity (NSE/BSE) trading system.**

## 1. Hard Execution & Capital Locks
- **Paper-First Invariant:** `config/small_step.json` MUST keep `"paper": true` and `"enable_live_trading": false`.
- **Dual-Gate Live Lock:** `adapters/angel_broker.py` MUST NEVER place a live order unless **both** `os.environ.get("ENABLE_LIVE_TRADING") == "true"` **and** `confirmed=True` are explicitly supplied. Never remove, bypass, or mock away this check in production code.
- **No Unbounded Orders:** Every entry order MUST have a computed `stop` (`require_stop: true`), `target`, and `qty` bounded by `min(max_loss_per_trade_inr // risk_ps, max_order_inr // entry)`.
- **Net-of-Charges Gate:** Never evaluate reward:risk on gross prices alone. `core/charges.py` (`min_reward_risk_net >= 1.5`) MUST pass before any order is submitted.

## 2. Dependency Blacklist (Core Runtime)
- `core/`, `engine/`, `web/`, `adapters/paper_broker.py`, `adapters/angel_broker.py`, `adapters/angel_scrip.py`, and `adapters/nse_data.py` MUST remain **100% Python 3.12 standard library only**.
- **Forbidden in core runtime:** `pandas`, `numpy`, `torch`, `requests`, `flask`, `fastapi`, `alpaca-trade-api`, or any external pip package.
- **Isolated ML Exception:** Heavy ML dependencies (`torch`, `huggingface_hub`, `pandas`) are strictly confined to `../Kronos/.venv` and invoked only via subprocess (`adapters/kronos_cone.py`) with graceful degradation (`available: False`).

## 3. Market & Data Integrity Blacklist
- **Never strip `.NS` / `.BO` suffixes** when normalizing NSE/BSE tickers.
- **Never use Yahoo Finance for live real-money execution:** Yahoo 5m bars are acceptable for Phase 1–2 paper testing only; Phase 3 live execution MUST use Angel One SmartAPI (`get_candle_data` / WebSocket) + `nse-live`.
- **Never feed unclosed bars to strategies or ML:** `closed_bars_until()` (`t + interval <= now`) is mandatory to prevent lookahead bias.
- **Never ignore T2T (`BE`/`BZ`), circuit buffers (`1.5%`), or `₹0.05` tick rounding.**
