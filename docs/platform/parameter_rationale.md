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
| Max positions / strategy | 3 | 10 (`RISK_MAX_POSITIONS_PER_STRATEGY`) | posture | T3 below |
| Pairs universe | 5 pairs | 20 same-sector pairs | posture | T3 below |
| Net exposure limit | 1.00 | 0.50 (`RISK_NET_EXPOSURE_LIMIT`) | posture | T4 below |
| Pairs z-entry | 1.5 | 2.0 (`PAIRS_Z_ENTRY`) | posture | T5 below |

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

## T3 — Diversification (posture)

**Old:** `max_positions_per_strategy = 3` forced a toy, highly concentrated book,
and `CANDIDATE_PAIRS` held only 5 pairs.

**New:**
- `RISK_MAX_POSITIONS_PER_STRATEGY = 10` (a two-leg pair counts as one position).
  This lets the book hold a diversified set of smaller positions; the single-
  position cap (10%) and gross/net caps still bind (e.g. ~10 pairs → ~20 legs at
  ≤6% each ≈ ≤120% gross, under the 150% gross cap).
- `CANDIDATE_PAIRS` expanded to **20 same-sector pairs** across Financials,
  Energy, Technology, Consumer Staples, Communication Services, Health Care and
  Consumer Discretionary. Same-sector is deliberate: both legs share common
  factor risk, the precondition for a stationary spread. All tickers are
  classified in `risk/sectors.py` so sector-exposure limits apply.

Pairs: GS/MS, JPM/BAC, C/WFC, USB/PNC (Financials); XOM/CVX, COP/EOG, SLB/HAL
(Energy); NVDA/AMD, AAPL/MSFT, AVGO/QCOM, ADBE/CRM (Technology); KO/PEP, PG/CL,
WMT/COST (Consumer Staples); GOOGL/META, VZ/T (Communication Services); PFE/MRK,
ABBV/BMY (Health Care); HD/LOW, MCD/SBUX (Consumer Discretionary).

**Kind:** posture (diversification stance), not a correctness fix.

## T4 — Net exposure posture (posture)

**Old:** `RISK_NET_EXPOSURE_LIMIT = 1.00` allowed the book to be fully
directional (|long − short| up to 100% of capital), which contradicts the
market-neutral framing of the strategy mix.

**New:** `RISK_NET_EXPOSURE_LIMIT = 0.50` — **partial neutrality**. Pairs are
dollar-neutral (net ~0) and PEAD adds a *bounded* directional tilt of at most
50% of capital. This keeps a clear net-exposure budget while still allowing
directional PEAD conviction. Configurable via env.

**Offline book under the new limit:** the offline pipeline's book is the GS/MS
pair (net ~0) plus one PEAD long (~4% of equity) → net ≈ 4% ≪ 50%, so it passes
unchanged; no test book adjustment was needed.

**Kind:** posture (neutrality stance).

## T5 — Pairs entry threshold (posture)

**Old:** `z_entry = 1.5`. **New:** `PAIRS_Z_ENTRY = 2.0` — the textbook 2σ entry:
open a spread position only when it is at least two standard deviations from its
mean. A higher bar means fewer, higher-conviction entries and fewer false
signals from normal noise. Configurable via env; the strategy reads it when
`z_entry` is not passed explicitly. **Kind:** posture.

---

## Summary — corrections vs posture

**Corrections** (fixing a bug or statistically-invalid value):
- T1 macro growth signal: `MANEMP` (a 12.6M level vs 50, always true) →
  `CFNAIMA3 > 0` (verified live that ISM/NAPM PMI is gone from FRED).
- T2 pairs formation window: 60 → 252 days (60 is spurious); min obs 30 → 200,
  with insufficient history now surfaced loudly.

**Posture choices** (defensible institutional defaults, all env-overridable):
- T3 diversification: max positions/strategy 3 → 10; pairs universe 5 → 20
  same-sector pairs.
- T4 net exposure: 1.00 → 0.50 (partial neutrality).
- T5 entry threshold: z-entry 1.5 → 2.0 (2σ).

Every value above is overridable via `config/settings.py` + `.env.example`; the
new value is the default. Live data sources were verified before committing
(T1 FRED PMI availability; T2 Polygon history depth).
