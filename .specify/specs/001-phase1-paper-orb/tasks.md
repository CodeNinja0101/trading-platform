# Tasks 001: Phase 1 Parallel Execution Plan (Ready for `/swarm`)

## Track 1 — Core Rules, Charges & Guards (`core/`)
- [ ] `core/config.py` & `config/small_step.json`: Small-Step Starter config loader + schema/constitution validator.
- [ ] `core/charges.py`: NSE MIS intraday charge calculator (brokerage, STT, NSE txn, SEBI, stamp duty, GST) + net R:R check.
- [ ] `core/guards.py`: `.NS`/`.BO` preservation, T2T (`BE`/`BZ`) filter, circuit-limit guard, stale-tick (`>10s`) guard, `₹0.05` tick rounding, deterministic `clientOrderId`.
- [ ] `core/audit.py`: Append-only JSONL audit logger (`logs/audit-YYYY-MM-DD.jsonl`).

## Track 2 — NSE Data & Kronos Adapters (`adapters/`)
- [ ] `adapters/nse_data.py`: Quote/bar normalizer for `nse-live`, `nse-bhavcopy`, and offline fixtures.
- [ ] `adapters/kronos_cone.py`: Strictly-causal subprocess wrapper for `../Kronos/.venv` (graceful no-op if `.venv` not installed yet).

## Track 3 — Paper Broker & `day-trader-skill` Integration (`adapters/`, `engine/`)
- [ ] `adapters/paper_broker.py`: Paper order/fill simulator with partial-fill SL qty recalculation, idempotency, `15:15 IST` flatten, and position reconciliation.
- [ ] `engine/orb_runner.py`: Orchestrates `day-trader-skill` (`scan` -> `entry` -> `exit` -> `timemachine` -> `size` -> `check`) + `core/charges.py` + `core/guards.py` + `paper_broker.py` + `audit.py`.

## Track 4 — Offline Test & Failure-Mode Suite (`tests/`)
- [ ] `tests/test_charges.py`: Net R:R & NSE MIS fee accuracy.
- [ ] `tests/test_guards.py`: Stale tick, T2T, circuit limit, tick rounding, duplicate `clientOrderId`.
- [ ] `tests/test_paper_broker.py`: Partial fill SL recalc, reconciliation mismatch halt, `15:15 IST` auto-flatten.
- [ ] `tests/test_e2e_replay.py`: Full offline NSE ORB day replay from `09:15` to `15:15 IST` verifying JSONL audit trail.
