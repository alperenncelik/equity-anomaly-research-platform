# PEAD earnings data-quality rules

The PEAD strategy (`strategies/pead_strategy.py`) trades post-earnings drift on a
**real, plausible, already-announced** earnings surprise. The EODHD calendar feed
returns placeholder rows for names it hasn't reported yet, which previously
produced phantom ±100% surprises. The strategy now rejects those at the source.

Audit any time with `python scripts/audit_pead_earnings.py [--days N]` — it dumps
the raw EODHD rows (network call lives only in that script, never in tests).
A representative run showed, of 254 US rows in a 5-day window: **181 `actual`
null**, **5 `actual = 0` with a non-zero estimate** (phantom-short candidates,
e.g. ZGN/PNST), 68 genuinely reported, and **no revenue fields** on the plan.

## Rules (a row is skipped unless all hold)

| Rule | Why |
|------|-----|
| `actual` EPS is not None | null actual = not reported |
| `actual != 0` when consensus ≠ 0 | EODHD `actual = 0` is a "not reported" placeholder; a genuine break-even EPS is rare, so skipping it is far safer than emitting a phantom ±100% |
| `\|EPS surprise\| ≤ PEAD_MAX_ABS_SURPRISE` (default 1.0) | extreme values are data artifacts |
| `report_date` strictly in the past | only trade earnings already announced (no today/future) |

A signal **requires** a valid, non-placeholder EPS surprise — PEAD never trades
on a contaminated number.

## Honest missing-data semantics

Revenue surprise and sentiment are unavailable on the current plan/deployment
(no revenue fields in the EODHD calendar; the FinBERT endpoint isn't deployed).
They are represented as **`None`**, never `0`:

- `PEADSignal.revenue_surprise_pct` / `sentiment_score` are `Optional[float]`.
- The combine math is unchanged (an unavailable sentiment contributes a neutral
  `0`), but **confidence boosts only on available confirming data**, so an
  EPS-only signal carries lower conviction.
- Consumers render `n/a` for `None`: the `/why` command
  (`agents/why_explainer._pead_figures`) and the portfolio-agent prompt — never a
  misleading `+0.0%` / `+0.00`.

## Settings

- `PEAD_MAX_ABS_SURPRISE` (default `1.0`) — plausibility bound on \|EPS surprise\|.
- `PEAD_MAX_HOLD_DAYS` (default `10`) — holding-period exit (see risk docs).
