# Parameter rationale

Rationale for the strategy/risk parameter recalibration (first intentional change
to trading behavior). Each entry: **old → new**, why, source, and whether it is a
**correction** (fixing a bug/invalid value) or a **posture** choice (a defensible
default for the fund's stance). All values remain env-overridable
(`config/settings.py` + `.env.example`).

| Parameter | Old | New | Kind | Why / Source |
|-----------|-----|-----|------|--------------|
| Macro growth signal | `MANEMP` vs 50 | `CFNAIMA3` vs 0 | correction | T1 below |
| Pairs formation window | 60 d | 252 d (`PAIRS_FORMATION_DAYS`) | correction | T2 below (Gatev 2006) |
| Pairs z-score window | (= formation) | 60 d (`PAIRS_ZSCORE_DAYS`) | posture | T2 below |
| Pairs min observations | 30 | 200 (`PAIRS_MIN_OBSERVATIONS`) | correction | T2 below |

---

## T1 — Macro growth signal (correction)

**Old:** `macro_regime.py` pulled FRED `MANEMP` (Manufacturing *employees*, a
level ≈ 12.6M) and tested `> 50`. That is always true, so the "PMI" vote was
dead and the regime effectively used only VIX + yield curve.

**Investigation (live, verified):**
- `NAPM`, `NAPMPMI` (ISM Manufacturing PMI) → FRED returns HTTP 400 "series does
  not exist" — ISM/NAPM series were removed from FRED. No 0–100 PMI is available
  on this plan.
- `CFNAI` = −0.1, `CFNAIMA3` = −0.03 (2026-05) — available and sane.

**New:** use **CFNAIMA3** (Chicago Fed National Activity Index, 3-month moving
average) with a **0 cutoff** — a mean-zero diffusion-style growth index where a
value **> 0 = above-trend growth**. The expansion test is therefore
`growth > 0`, which is economically correct (vs. comparing a 12-million level to
50). Configurable via `MACRO_GROWTH_SERIES` / `MACRO_GROWTH_CUTOFF`.

**Source:** Federal Reserve Bank of Chicago, CFNAI —
https://www.chicagofed.org/research/data/cfnai/current-data (CFNAI-MA3 ≈ 0 marks
trend growth; the index is constructed to have mean 0 and std 1).

The `MacroRegime.pmi` field was renamed to `growth` (state, features, scheduler,
tests updated) to stop mislabeling the indicator.

## T2 — Pairs cointegration formation window (correction)

**Old:** cointegration test + hedge-ratio estimation ran on a 60-day window with
a 30-observation minimum. 60 trading days is too short to establish a
cointegrating relationship — it produces spurious cointegration and unstable
hedge ratios.

**New:**
- `PAIRS_FORMATION_DAYS = 252` (~1 year) for the Engle-Granger test and the OLS
  hedge-ratio/spread estimation. The ~12-month formation period is the standard
  convention in the pairs-trading literature.
- `PAIRS_ZSCORE_DAYS = 60` — the z-score is computed on a shorter *trailing*
  window of the spread, so entries react to recent divergence while the
  relationship itself is estimated on the long window (posture choice).
- `PAIRS_MIN_OBSERVATIONS = 200` — if a pair has fewer usable closes, the
  strategy logs a **WARNING** and emits no signal for that pair (rather than
  silently producing nothing, which would hide a data-plan shortfall).

**Live verification:** `PolygonClient.get_closes(ticker, lookback_days=252)`
returned a full 252 closes for AAPL/GS/XOM on the current plan — enough for the
252-day formation window.

**Source:** Gatev, Goetzmann & Rouwenhorst, "Pairs Trading: Performance of a
Relative-Value Arbitrage Rule," Review of Financial Studies 19(3), 2006 (12-month
formation period).
