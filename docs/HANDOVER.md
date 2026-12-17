# Operational Handover (`HANDOVER.md`)

## 1. Plain-English Mental Model
The platform is a **rule-first Indian intraday ORB engine**:
1. Between `09:15–09:30 IST`, it records each watchlist stock's Opening Range (high & low).
2. At every 5-minute bar close (`09:35`–`15:00 IST`), if a stock closes above its OR high **on the current bar** (`max_trigger_age_bars: 1`) and passes T2T/circuit/stale-tick guards, it sizes the trade to risk at most `₹500` (`max_order_inr: ₹25,000`), verifies net R:R `>= 1.5` after NSE MIS taxes, and enters a paper bracket order.
3. Every 5 minutes it checks open positions for **Stop** or **Target** hits, and at **`15:15 IST`** it flattens everything before broker MIS auto-square-off.

## 2. Repositories & Paths
- **Platform Repo:** `https://github.com/CodeNinja0101/trading-platform`
- **Local Workspace:** `C:\Users\Krushna\.gemini\antigravity\scratch\indian-trading-platform`
- **Sibling Projects:** `day-trader-skill` (adapted for `.NS`/`.BO`, IST, INR), `Kronos` (ML weights + `.venv`), `market-lab`, `nse-mcp`, `spec-kit`.

## 3. Running Locally
```powershell
cd C:\Users\Krushna\.gemini\antigravity\scratch\indian-trading-platform
C:\Users\Krushna\AppData\Local\Programs\Python\Python312\python.exe -m web.dashboard
# Open http://127.0.0.1:8765/
```

## 4. Cloud Automation
- **Workflow:** `.github/workflows/paper-orb.yml` (`Mon–Fri` `03:45 UTC` / `09:15 IST` + manual `workflow_dispatch`).
- **Artifacts & State:** Automatically commits `state/daily-YYYY-MM-DD.json` and `logs/audit-YYYY-MM-DD.jsonl` back to `main`.

## 5. Current Milestone
- **Tier:** Small-Step Starter (`₹50,000` capital, `₹500` max loss/trade, `₹1,500` daily max loss).
- **Escalation Goal:** Accumulate **≥20 verified paper trades** with positive net expectancy and zero risk-gate failures before scaling to `₹1,00,000 / ₹1,000 / ₹3,000` or enabling Angel One live mode.
