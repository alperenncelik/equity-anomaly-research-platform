# Results — evidence trail for the edge-research program

Every number in [`docs/research/edge-research-log.md`](../docs/research/edge-research-log.md) and
[`docs/research/RESEARCH_SUMMARY.md`](../docs/research/RESEARCH_SUMMARY.md) traces to one of the committed
JSON artifacts below. Each JSON is the raw output of a `scripts/` backtest/diagnostic
(offline, dev-only; the live pipeline is never touched).

**Reproduce:** all runs are deterministic and read from the on-disk price/earnings cache,
so re-running the command below regenerates the same numbers. All PEAD/stat-arb commands
need `EODHD_API_KEY` (earnings) + `POLYGON_API_KEY` (prices) in `.env`; the first fetch is
cached thereafter. Prefix each with `source venv/bin/activate && set -a; source .env; set +a`.

**No fabrication:** these are pure-code outputs. Where a datum is not in the connectors
(real borrow rates, dollar-ADV/capacity, VIX) the log says "unavailable" or labels a
disclosed proxy/assumption — it is never invented.

| # | artifact | backs | script + command (reproduce) |
|---|---|---|---|
| §1 | `pairs_backtest.json` | Pairs Phase-0 backtest (risk overlay) | `python scripts/backtest_pairs.py --start 2022-07-01 --end 2026-06-30 --json bt_overlay.json` |
| §1 | `pairs_walkforward.json` | Pairs walk-forward | earlier ad-hoc pairs-WF harness — **NOT** in current `scripts/` (pairs was shelved at NO-EDGE before the WF harness was generalized into `peadbt/`/`statarb/`). Committed as the artifact of record; the pairs *backtest* above is reproducible. |
| §2 | `statarb_backtest.json` | Stat-arb Phase-0 backtest | `python scripts/backtest_statarb.py --start 2022-07-01 --end 2026-06-30 --json statarb.json` |
| §2 | `statarb_walkforward.json` | Stat-arb walk-forward | `python scripts/backtest_statarb_wf.py --start 2022-07-01 --end 2026-06-30 --json statarb_wf.json` |
| §3 | `pead_data_audit.json` | PEAD data feasibility (EPS-only, no revenue) | `python scripts/audit_pead_feasibility.py --start 2022-01-01 --end 2026-06-30 --json pead_feasibility.json` |
| §3 | `pead_long_walkforward_uncapped.json` | Long WF, uncapped (−79% DD) | `python scripts/backtest_pead_wf.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --json pead_wf_wide.json` |
| §3 | `pead_long_walkforward_capped.json` | Long WF, 1.5× gross cap | `python scripts/backtest_pead_wf.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --max-gross-exposure 1.5 --json pead_wf_wide_capped.json` |
| §3 | `pead_long_walkforward_diversified.json` | Long WF, diversified (the GO) | `python scripts/backtest_pead_wf.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --notional-pct 0.01 --json pead_wf_wide_diversified.json` |
| §3 | `pead_long_walkforward_hedged.json` | Long WF hedged + aligned-beta market split (bull-beta finding) | `python scripts/backtest_pead_wf.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --notional-pct 0.01 --spy-hedge --json pead_wf_wide_hedged.json` |
| §3/§4 | `pead_market_adjusted_car.json` | Per-event market-adjusted CAR (long negative, short positive) | `python scripts/pead_market_adjusted.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --no-beta-adj --book-hold 10 --json pead_market_adjusted.json` |
| §4 | `pead_short_walkforward.json` | Short-only + SPY hedge / dollar-neutral WF (the market-neutral GO) | `python scripts/backtest_pead_short.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --notional-pct 0.01 --json pead_wf_short.json` |
| §5 | `pead_short_borrow_stress.json` | Borrow/capacity stress (borrow-robust) | `python scripts/backtest_pead_short_borrow.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --notional-pct 0.01 --json pead_wf_short_borrow.json` |
| §6 | `pead_short_regime_robustness.json` | Regime conditioning (bull-conditional red flag) | `python scripts/backtest_pead_short_regime.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --notional-pct 0.01 --json pead_wf_short_regime.json` |
| §7 | `pead_short_regime_filter.json` | 200-MA risk-off filter (salvage rejected) | `python scripts/backtest_pead_short_regime_filter.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --notional-pct 0.01 --json pead_wf_short_regime_filter.json` |

Supporting (not cited in a specific table, kept for completeness):
- `insider_cluster_exploratory_2015plus.json` -- EXPLORATORY insider CLUSTER-BUY event study (the step after the coverage preflight): hedged LONG event book on Form-4 open-market cluster buys (>= 2 distinct owners, code `P`, within 30 days, non-overlapping) over the PIT tier1+2 universe incl. delisted episodes, 2015-2026, hold 60, net of peadmc's ADV cost model + 10% participation cap + 1.0x gross cap, total-return prices. PRIMARY readout is the DECAY GATE (net Sharpe >= 0.3 in BOTH halves, split at 2020-12-31) because insider buying is heavily published. Design frozen in `insiderbt/design.py` (deliberately NOT a params.py -- exploratory/off-ledger, ledger stays N=12, no DSR, no GO/NO-GO): `python scripts/run_insider_cluster.py`.
- `insider_coverage_preflight.json` -- READ-ONLY coverage/breadth/density preflight for SEC Form-4 open-market insider BUYING (transaction code `P`) across the PIT tier1+2 universe (incl. delisted episodes), sourced from SEC EDGAR's own bulk quarterly Insider Transactions Data Sets (2015Q1..latest, free, no API quota). Exploratory/off-ledger; pre-declared breadth+cluster floors; descriptive only (no signal, no returns, no backtest). EODHD was REJECTED as the source: its `/sec-filings/{symbol}/form4` feed 404s for every delisted name (survivorship-biased at the source) and full pagination needed ~12k quota calls: `python scripts/preflight_insider_coverage.py`.
- `eodhd_entitlement_audit.json` -- READ-ONLY capability audit of what the EXISTING EODHD entitlement serves beyond daily EOD + fundamentals (intraday, insider, short interest, news/sentiment, calendars, index historical constituents, options, economic/macro); exploratory/off-ledger, <=500-call budget: `set -a; source .env; set +a; venv/bin/python scripts/probe_eodhd_entitlement.py`.
- `execution_window_profile.json` -- intraday execution-window profile (trades-only spread proxies + volume/vol by ET time-of-day bucket, 47 GP names, 2026-01-01..2026-06-30); backs the 2026-07-21 exploratory addendum: `python scripts/run_execution_window.py --json results/execution_window_profile.json`.
- `pead_backtest_baseedge.json` — single-window PEAD base-edge backtest (`scripts/backtest_pead.py`).
- `pead_walkforward_31name.json` — the initial 31-name PEAD WF (Sharpe 1.11) that motivated
  the broad-universe test: `python scripts/backtest_pead_wf.py --start 2022-01-01 --end 2026-06-30 --json pead_wf.json` (default `data/pead_universe.txt`, 31 names).

Figures generated from these JSONs live in [`docs/research/figures/`](../docs/research/figures/) — regenerate
with `python scripts/make_research_figures.py`.
