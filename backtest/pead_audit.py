"""backtest/pead_audit.py — OFFLINE PEAD earnings-data feasibility audit (pure).

The question this answers: do we have clean, point-in-time earnings-surprise history
to backtest Post-Earnings Announcement Drift, or would a backtest just measure data
noise? This module holds the CLASSIFICATION + AGGREGATION + PRE-REGISTERED VERDICT
logic; the actual EODHD fetch lives in scripts/audit_pead_feasibility.py.

For each historical earnings event we decide:
  * COMPUTABLE — a non-null consensus estimate AND actual EPS exist (and the
    consensus is non-zero), so an EPS % surprise can be formed at all;
  * USABLE — computable AND plausible: not an EODHD ``actual==0`` placeholder
    (which manufactures a phantom ±100% surprise) and within PEAD_MAX_ABS_SURPRISE.

The EPS-surprise semantics MIRROR strategies/pead_strategy._eps_surprise EXACTLY,
so the audit measures precisely what the live strategy (and any backtest built on
this feed) would actually be able to trade — no more optimistic, no less.

Stdlib only, network-free, JSON-safe native floats (never NaN/inf; missing → None)
so the classification is unit-tested on a synthetic sample (tests/test_pead_audit.py).
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import date

# ── plausibility flags (a single event may raise several) ─────────────────────
FLAG_NO_ACTUAL = "no_actual"  # actual EPS null → not reported (yet)
FLAG_NO_ESTIMATE = "no_estimate"  # consensus null → nothing to compare against
FLAG_CONSENSUS_ZERO = "consensus_zero"  # consensus == 0 → cannot normalize
FLAG_ACTUAL_ZERO_PLACEHOLDER = "actual_zero_placeholder"  # actual==0 w/ nonzero est
FLAG_EXCEEDS_MAX_ABS = "exceeds_max_abs"  # |surprise| > max_abs → data artifact
FLAG_EXACT_ZERO_SURPRISE = "exact_zero_surprise"  # actual == consensus (both nonzero)
FLAG_BAD_REPORT_DATE = "bad_report_date"  # missing/unparseable announcement date
FLAG_TIMING_UNKNOWN = "timing_unknown"  # before/after-market not provided

_KNOWN_TIMINGS = {"BeforeMarket", "AfterMarket"}

# ── PRE-REGISTERED feasibility thresholds (fixed BEFORE any run; do not move) ──
# These pin the go/no-go so the verdict can't be reverse-fit to whatever the data
# happens to show. Rationale in the audit report / cookbooks.
COVERAGE_MIN = 0.80  # ≥80% of events have BOTH a non-null estimate and actual
USABLE_MIN = 0.70  # ≥70% of events yield a plausible, computable surprise
PLACEHOLDER_MAX = 0.05  # ≤5% actual==0 placeholders (phantom ±100% risk)
EXCEEDS_MAX = 0.02  # ≤2% |surprise| > max_abs artifacts
TIMING_KNOWN_MIN = 0.50  # ≥50% of events expose before/after-market timing
EARLY_START_MIN = 0.80  # ≥80% of tickers have usable history by EARLY_START_BY
EARLY_START_BY = "2022-06-30"  # a full 2022→2026 backtest needs data this early

# What a single earnings snapshot CANNOT tell us — printed verbatim by the script.
POINT_IN_TIME_CAVEATS: tuple[str, ...] = (
    "The 'estimate' is the consensus AS STORED by EODHD today; we cannot verify it "
    "is the FROZEN pre-announcement consensus rather than a later revision/restatement.",
    "The 'actual' EPS may be GAAP or a normalized figure; splits/restatements can "
    "silently re-key past values. A live PEAD trade only ever saw the value as of the "
    "report_date — this audit sees whatever the feed serves now.",
    "No analyst-estimate DISPERSION is provided, so a true point-in-time SUE "
    "(surprise / std of analyst estimates) is not computable; the per-ticker "
    "'surprise_std' below is a realized-surprise proxy, NOT forward dispersion.",
    "Absence of a placeholder does NOT prove the estimate was point-in-time correct; "
    "it only proves both numbers exist and are numerically plausible.",
)


def _fnum(x) -> float | None:
    """Coerce to a native float, or None. Never returns NaN/inf (→ None)."""
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def _parse_date(x) -> date | None:
    if not x:
        return None
    try:
        return date.fromisoformat(str(x))
    except ValueError:
        return None


# ── per-event classification ──────────────────────────────────────────────────


@dataclass
class EventAudit:
    ticker: str
    report_date: str | None
    period_date: str | None
    timing: str | None
    actual_eps: float | None
    consensus_eps: float | None
    revenue_actual: float | None
    revenue_estimate: float | None
    raw_eps_surprise: float | None  # (a-c)/|c| whenever computable — even if implausible
    eps_surprise: float | None  # the value the STRATEGY would use, else None
    revenue_surprise: float | None
    has_estimate: bool
    has_actual: bool
    computable: bool  # non-null estimate AND actual AND consensus != 0
    usable: bool  # computable AND plausible (strategy._eps_surprise would return non-None)
    timing_known: bool
    report_date_ok: bool
    flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "ticker": self.ticker,
            "report_date": self.report_date,
            "period_date": self.period_date,
            "timing": self.timing,
            "actual_eps": self.actual_eps,
            "consensus_eps": self.consensus_eps,
            "revenue_actual": self.revenue_actual,
            "revenue_estimate": self.revenue_estimate,
            "raw_eps_surprise": self.raw_eps_surprise,
            "eps_surprise": self.eps_surprise,
            "revenue_surprise": self.revenue_surprise,
            "computable": self.computable,
            "usable": self.usable,
            "timing_known": self.timing_known,
            "report_date_ok": self.report_date_ok,
            "flags": list(self.flags),
        }


def classify_event(row: dict, max_abs: float) -> EventAudit:
    """Classify one normalized earnings row (see EODHDClient.get_earnings_history).

    `max_abs` is settings.pead_max_abs_surprise — the same bound the live strategy
    uses. The EPS-surprise logic here is a faithful mirror of
    strategies/pead_strategy._eps_surprise (actual==0 → placeholder, consensus 0 →
    unnormalizable, |surprise|>max_abs → artifact), so `usable` == "the strategy
    would have gotten a tradable surprise from this event".
    """
    actual = _fnum(row.get("actual_eps"))
    consensus = _fnum(row.get("consensus_eps"))
    rev_a = _fnum(row.get("revenue_actual"))
    rev_e = _fnum(row.get("revenue_estimate"))
    timing = row.get("timing")
    rd_raw = row.get("report_date")

    flags: list[str] = []
    has_actual = actual is not None
    has_estimate = consensus is not None
    if not has_actual:
        flags.append(FLAG_NO_ACTUAL)
    if not has_estimate:
        flags.append(FLAG_NO_ESTIMATE)

    raw = None
    eps_surprise = None
    computable = has_actual and has_estimate and consensus != 0
    if has_estimate and consensus == 0:
        flags.append(FLAG_CONSENSUS_ZERO)

    if computable:
        raw = (actual - consensus) / abs(consensus)
        if actual == 0:
            # EODHD 'not reported' placeholder — a genuine break-even EPS is rare and
            # skipping it is far safer than emitting a phantom ±100% signal.
            flags.append(FLAG_ACTUAL_ZERO_PLACEHOLDER)
        elif abs(raw) > max_abs:
            flags.append(FLAG_EXCEEDS_MAX_ABS)
        elif raw == 0:
            flags.append(FLAG_EXACT_ZERO_SURPRISE)
            eps_surprise = 0.0  # actual == consensus (both nonzero): usable, no signal
        else:
            eps_surprise = raw

    usable = eps_surprise is not None

    revenue_surprise = None
    if rev_a is not None and rev_e is not None and rev_e != 0:
        revenue_surprise = (rev_a - rev_e) / abs(rev_e)

    parsed_rd = _parse_date(rd_raw)
    report_date_ok = parsed_rd is not None
    if not report_date_ok:
        flags.append(FLAG_BAD_REPORT_DATE)

    timing_known = timing in _KNOWN_TIMINGS
    if not timing_known:
        flags.append(FLAG_TIMING_UNKNOWN)

    return EventAudit(
        ticker=str(row.get("ticker", "")),
        report_date=str(rd_raw) if rd_raw else None,
        period_date=str(row.get("period_date")) if row.get("period_date") else None,
        timing=timing if timing else None,
        actual_eps=actual,
        consensus_eps=consensus,
        revenue_actual=rev_a,
        revenue_estimate=rev_e,
        raw_eps_surprise=raw,
        eps_surprise=eps_surprise,
        revenue_surprise=revenue_surprise,
        has_estimate=has_estimate,
        has_actual=has_actual,
        computable=computable,
        usable=usable,
        timing_known=timing_known,
        report_date_ok=report_date_ok,
        flags=flags,
    )


# ── aggregation ───────────────────────────────────────────────────────────────


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


def _pctile(sorted_vals: list[float], q: float) -> float | None:
    """Linear-interpolated percentile (q in [0,1]) of a pre-sorted list."""
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 6)
    pos = q * (len(sorted_vals) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return round(sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac, 6)


def _surprise_distribution(vals: list[float]) -> dict:
    """min / p05 / median / mean / p95 / max / std of a surprise sample."""
    if not vals:
        return {"n": 0}
    s = sorted(vals)
    return {
        "n": len(s),
        "min": round(s[0], 6),
        "p05": _pctile(s, 0.05),
        "median": round(statistics.median(s), 6),
        "mean": round(statistics.fmean(s), 6),
        "p95": _pctile(s, 0.95),
        "max": round(s[-1], 6),
        "std": round(statistics.pstdev(s), 6) if len(s) > 1 else 0.0,
    }


def aggregate_ticker(ticker: str, events: list[EventAudit]) -> dict:
    """Per-ticker coverage / plausibility / timing / history-depth summary."""
    n = len(events)
    n_est = sum(e.has_estimate for e in events)
    n_act = sum(e.has_actual for e in events)
    n_comp = sum(e.computable for e in events)
    n_usable = sum(e.usable for e in events)
    n_placeholder = sum(FLAG_ACTUAL_ZERO_PLACEHOLDER in e.flags for e in events)
    n_exceeds = sum(FLAG_EXCEEDS_MAX_ABS in e.flags for e in events)
    n_exact_zero = sum(FLAG_EXACT_ZERO_SURPRISE in e.flags for e in events)
    n_timing = sum(e.timing_known for e in events)
    n_rd_ok = sum(e.report_date_ok for e in events)
    n_rev = sum(e.revenue_surprise is not None for e in events)

    usable_dates = sorted(e.report_date for e in events if e.usable and e.report_date_ok)
    all_rds = [e.report_date for e in events if e.report_date_ok]
    dup_dates = sorted({d for d in all_rds if all_rds.count(d) > 1})

    surprises = [e.eps_surprise for e in events if e.eps_surprise is not None]

    return {
        "ticker": ticker,
        "n_events": n,
        "n_with_estimate": n_est,
        "n_with_actual": n_act,
        "n_computable": n_comp,
        "n_usable": n_usable,
        "n_placeholder": n_placeholder,
        "n_exceeds_max_abs": n_exceeds,
        "n_exact_zero": n_exact_zero,
        "n_revenue_computable": n_rev,
        "coverage": _rate(n_comp, n),
        "usable_rate": _rate(n_usable, n),
        "placeholder_rate": _rate(n_placeholder, n),
        "timing_known_rate": _rate(n_timing, n),
        "report_date_rate": _rate(n_rd_ok, n),
        "earliest_usable": usable_dates[0] if usable_dates else None,
        "latest_usable": usable_dates[-1] if usable_dates else None,
        "early_start_ok": bool(usable_dates and usable_dates[0] <= EARLY_START_BY),
        "duplicate_report_dates": dup_dates,
        # realized-surprise std — a SUE *proxy* (NOT forward analyst dispersion).
        "surprise_std_proxy": round(statistics.pstdev(surprises), 6)
        if len(surprises) > 1
        else None,
        "surprise": _surprise_distribution(surprises),
    }


def aggregate_all(per_ticker: dict[str, list[EventAudit]]) -> dict:
    """Aggregate every ticker's events into an overall feasibility summary."""
    tickers = sorted(per_ticker)
    per = {t: aggregate_ticker(t, per_ticker[t]) for t in tickers}
    all_events = [e for t in tickers for e in per_ticker[t]]
    n = len(all_events)

    n_comp = sum(e.computable for e in all_events)
    n_usable = sum(e.usable for e in all_events)
    n_placeholder = sum(FLAG_ACTUAL_ZERO_PLACEHOLDER in e.flags for e in all_events)
    n_exceeds = sum(FLAG_EXCEEDS_MAX_ABS in e.flags for e in all_events)
    n_timing = sum(e.timing_known for e in all_events)
    n_rd_ok = sum(e.report_date_ok for e in all_events)
    n_rev = sum(e.revenue_surprise is not None for e in all_events)

    n_tickers = len(tickers)
    n_early = sum(per[t]["early_start_ok"] for t in tickers)
    all_surprises = [e.eps_surprise for e in all_events if e.eps_surprise is not None]

    return {
        "n_tickers": n_tickers,
        "n_events": n,
        "coverage": _rate(n_comp, n),
        "usable_rate": _rate(n_usable, n),
        "placeholder_rate": _rate(n_placeholder, n),
        "exceeds_rate": _rate(n_exceeds, n),
        "timing_known_rate": _rate(n_timing, n),
        "report_date_rate": _rate(n_rd_ok, n),
        "revenue_coverage": _rate(n_rev, n),
        "n_tickers_early_start": n_early,
        "early_start_rate": _rate(n_early, n_tickers),
        "avg_events_per_ticker": round(n / n_tickers, 2) if n_tickers else None,
        "surprise_distribution": _surprise_distribution(all_surprises),
        "per_ticker": per,
    }


# ── PRE-REGISTERED verdict ────────────────────────────────────────────────────


def evaluate_verdict(agg: dict) -> dict:
    """Map the aggregate actuals to PASS/FAIL against the PRE-REGISTERED thresholds
    and an overall GO / CONDITIONAL / NO-GO for backtesting PEAD. Pure — no goalpost
    moving: thresholds are the module constants. A None actual FAILS its check.

    GO           — all CORE and all SECONDARY checks pass.
    CONDITIONAL  — all CORE checks pass but timing/history caveats remain (backtest
                   on the qualifying subset, EPS-only, with entry-timing caveats).
    NO-GO        — a CORE data-quality check fails; a backtest would mostly measure
                   estimate/surprise noise.
    """
    checks: list[dict] = []

    def add(name: str, actual, direction: str, threshold: float, core: bool) -> None:
        if actual is None:
            passed = False
        elif direction == ">=":
            passed = actual >= threshold
        else:  # "<="
            passed = actual <= threshold
        checks.append(
            {
                "name": name,
                "actual": actual,
                "direction": direction,
                "threshold": threshold,
                "core": core,
                "passed": bool(passed),
            }
        )

    add("Surprise coverage", agg.get("coverage"), ">=", COVERAGE_MIN, True)
    add("Usable (plausible) rate", agg.get("usable_rate"), ">=", USABLE_MIN, True)
    add("Placeholder rate", agg.get("placeholder_rate"), "<=", PLACEHOLDER_MAX, True)
    add("Exceeds-max-abs rate", agg.get("exceeds_rate"), "<=", EXCEEDS_MAX, True)
    add("Timing-known rate", agg.get("timing_known_rate"), ">=", TIMING_KNOWN_MIN, False)
    add("Early-history rate", agg.get("early_start_rate"), ">=", EARLY_START_MIN, False)

    core_pass = all(c["passed"] for c in checks if c["core"])
    all_pass = all(c["passed"] for c in checks)
    verdict = "GO" if all_pass else ("CONDITIONAL" if core_pass else "NO_GO")

    rev_cov = agg.get("revenue_coverage") or 0.0
    revenue_note = "EPS-only" if rev_cov < 0.10 else "EPS+revenue"

    # Recommended universe: tickers that individually clear the CORE data bars.
    def _at_least(v, floor: float) -> bool:  # None (undefined) never clears the bar
        return v is not None and v >= floor

    def _at_most(v, ceil: float) -> bool:  # None (undefined) never clears the bar
        return v is not None and v <= ceil

    per = agg.get("per_ticker") or {}
    rec_universe = sorted(
        t
        for t, s in per.items()
        if _at_least(s.get("coverage"), COVERAGE_MIN)
        and _at_least(s.get("usable_rate"), USABLE_MIN)
        and _at_most(s.get("placeholder_rate"), PLACEHOLDER_MAX)
    )
    starts = [
        s["earliest_usable"] for s in per.values() if s.get("earliest_usable")
    ]
    rec_period = {
        "start": max(starts) if starts else None,  # latest first-event = common start
        "note": "start = latest per-ticker first usable event (common backtestable window)",
    }

    return {
        "verdict": verdict,
        "checks": checks,
        "revenue_note": revenue_note,
        "recommended_universe": rec_universe,
        "recommended_universe_size": len(rec_universe),
        "recommended_period": rec_period,
        "point_in_time_caveats": list(POINT_IN_TIME_CAVEATS),
    }
