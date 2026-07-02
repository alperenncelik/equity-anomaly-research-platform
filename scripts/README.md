# scripts/

Standalone operational/diagnostic scripts (not imported by the application, not
part of the test suite). Run them with the project venv from the repo root.

- `diagnose_eodhd.py` — probe EODHD endpoints/plan and print HTTP status/body
  (`python scripts/diagnose_eodhd.py`).

## lowbeta (H1) — run in THIS order (pre-registration)

1. `probe_polygon_history.py` — measure how far back the Polygon plan serves
   daily bars; writes the registered-window record
   (`python scripts/probe_polygon_history.py --json results/polygon_history_probe.json`).
   Commit the JSON BEFORE any lowbeta backtest.
2. `backtest_lowbeta_wf.py` — walk-forward validation of the sector-neutral
   BAB book against the pre-registered bars in `lowbeta/params.py`
   (`python scripts/backtest_lowbeta_wf.py --start <registered> --end 2026-06-30 --json lowbeta_wf.json`).
