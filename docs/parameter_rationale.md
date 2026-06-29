# Parameter rationale

Rationale for the strategy/risk parameter recalibration (first intentional change
to trading behavior). Each entry: **old → new**, why, source, and whether it is a
**correction** (fixing a bug/invalid value) or a **posture** choice (a defensible
default for the fund's stance). All values remain env-overridable
(`config/settings.py` + `.env.example`).

| Parameter | Old | New | Kind | Why / Source |
|-----------|-----|-----|------|--------------|
| Macro growth signal | `MANEMP` vs 50 | `CFNAIMA3` vs 0 | correction | see below |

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
