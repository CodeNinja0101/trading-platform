# Bug & Regression Ledger (`BUGS.md`)

| Date | Area | Symptom / Failure Mode | Root Cause | Fix & Regression Test |
|---|---|---|---|---|
| 2026-12-16 | `day-trader-skill` | `.NS` / `.BO` tickers turned into `RELIANCE-NS` | `sym.upper().replace(".", "-")` designed only for US class shares (`BRK.B`) | Preserved `.NS`/`.BO` suffixes in `to_yahoo` / `yahoo_symbol` (`tests/test_india.py`) |
| 2026-12-16 | `core/guards.py` | `round_tick(1272.13, 0.05)` returned `1272.13` instead of `1272.15` | `Decimal.quantize(Decimal("0.05"))` sets exponent `-2` (`0.01`), not `0.05` multiples | Changed to `(d / t).quantize(1) * t` (`tests/test_guards.py`) |
| 2026-12-16 | `engine/orb_runner.py` | Live dry-run on `LT.NS` entered 30 min after breakout right before pullback | No check on how many bars had elapsed since trigger bar | Added `max_trigger_age_bars: 1` guard (`tests/test_e2e_replay.py::test_late_breakout_blocked`) |
| 2026-12-16 | `engine/paper_loop.py` | A single Yahoo `HTTP 429` or timeout could crash the 6-hour loop | Unhandled exception in `fetch_fn(sym)` | Wrapped per-symbol fetch/eval in `try/except`, logging `FETCH_ERROR` (`test_paper_loop_survives_transient_fetch_error`) |
| 2026-12-17 | `web/dashboard.py` | `LoopManager` stopped advancing after `09:35 IST` | Unprotected `while` loop + unaligned 300s sleep | Added `try/except` with `LOOP_ERROR` logging and exact 5m bar-close alignment (`+2s`) |
| 2026-12-17 | `adapters/kronos_worker.py` | `p10`/`p90` were averaged-path min/max instead of true quantiles | `KronosPredictor.predict()` averages across `sample_count` internally | Switched to `predict_batch([x_df]*N, sample_count=1)` + `np.percentile(..., [10, 50, 90])` |
| 2026-12-17 | `engine/orb_runner.py` | Long-only unfiltered ORB lost `-₹10,645` in 60d NSE backtest | Missing RVOL filter & short-side MIS ORB on down days | Added `min_rvol: 1.5` + `allow_short_mis: true` (`test_short_orb_and_rvol_filter`) |
