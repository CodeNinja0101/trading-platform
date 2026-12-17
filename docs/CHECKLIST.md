# Verification Checklist (`CHECKLIST.md`)

Run these gates before approving any code change or enabling a new trading phase.

## 1. Pre-Commit / CI Gate (Mandatory)
- [ ] **All offline unit & replay tests pass:**
  ```powershell
  python -m unittest discover -s tests -v
  ```
- [ ] **Live lock intact:** Confirm `config/small_step.json` has `"paper": true` and `"enable_live_trading": false`.
- [ ] **No unapproved dependencies:** Confirm zero third-party imports in `core/`, `engine/`, `web/`, and `adapters/` (except `adapters/kronos_worker.py` which runs only inside `Kronos/.venv`).
- [ ] **No secrets committed:** Verify `git status` / `git diff` contains no API keys, TOTP secrets, or passwords.

## 2. Live Paper Dashboard Smoke Check
- [ ] Start `python -m web.dashboard` and open `http://127.0.0.1:8765/`.
- [ ] Confirm header shows `PAPER (LIVE LOCKED)` and live `Nifty 50` / `India VIX` badges.
- [ ] Click `Check ORB` on a symbol and verify a new row appears in **Immutable JSONL Audit Trail**.

## 3. Pre-Live Escalation Gate (Phase 3 — Not Yet Unlocked)
- [ ] **≥20 verified paper trades** logged in `logs/audit-*.jsonl` with positive net expectancy (`net_realized_pnl > 0`).
- [ ] `AngelScripMaster.refresh()` cached and verified against NSE/BSE tokens.
- [ ] Angel One read-only `login()` + `reconcile()` tested against real account before any `place_order()`.
- [ ] Live bar feed switched from Yahoo Finance to Angel One `get_candle_data()` / WebSocket.
