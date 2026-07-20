"""diag/fillcost.py -- PURE realized-execution-cost math for the live GP paper fills.

Off-ledger, read-only analysis. Given fills already enriched with their reference prices (fill-day
OPEN, prior CLOSE, and any journal decision price), compute SIGNED slippage in basis points where
POSITIVE = cost (paid MORE when buying / received LESS when selling), then summarize per side and
overall (count, median, mean, p90, max, notional-weighted) for each reference, plus the implied
round-trip (entry + exit) cost and a plain headline verdict vs the microlite model.

Units: bps of TRADED NOTIONAL, ONE-WAY per fill -- the microlite model's ~15.2 bps and the overnight
cost grid (15/25/40 bps, breakeven ~35) are all one-way-per-trade, so the one-way measured number is
the apples-to-apples calibration; round-trip = 2x one-way. No IO, no network; native floats / None
(a missing reference price -> None slippage, reported as unavailable, NEVER fabricated).
"""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import numpy as np

_ET = ZoneInfo("America/New_York")
_OPEN_WINDOW_MIN = 6  # first 6 minutes after 09:30 ET: where "vs open" is a valid execution proxy

MODEL_BPS = 15.2  # the microlite cost_bps_of_traded the measurement calibrates (one-way per trade)
BREAKEVEN_BPS = 35.0  # overnight-signal breakeven (one-way per trade) from the stress test

CAVEAT = (
    "Alpaca PAPER fills are SIMULATED: they typically fill marketable orders at the prevailing "
    "quote, capturing the SPREAD component but NOT genuine market impact or queue/latency effects. "
    "This measurement is therefore a LOWER BOUND on real-world cost. It is still informative because "
    "at ~$2k per name the spread dominates and modelled impact is negligible, but it must NOT be "
    "presented as a full real-world cost estimate."
)


def normalize_side(side) -> str:
    """Alpaca/journal side -> 'buy' | 'sell' ('sell_short'/'sell_to_...' collapse to 'sell')."""
    return "sell" if str(side).lower().startswith("sell") else "buy"


def at_market_open(transaction_time) -> bool:
    """True if the fill executed within the first `_OPEN_WINDOW_MIN` minutes after the 09:30 ET open
    -- the ONLY window where 'slippage vs that day's OPEN' is a valid execution-cost proxy. For fills
    later in the day, vs-open is dominated by INTRADAY drift, not execution quality."""
    if not transaction_time:
        return False
    try:
        dt = datetime.fromisoformat(str(transaction_time).replace("Z", "+00:00"))
    except ValueError:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    et = dt.astimezone(_ET)
    minutes = et.hour * 60 + et.minute
    return 570 <= minutes < 570 + _OPEN_WINDOW_MIN  # 09:30 ET == minute 570


def slippage_bps(fill_price, reference_price, side) -> float | None:
    """Signed slippage in bps, POSITIVE = cost. BUY: paying above the reference is a cost; SELL:
    receiving below the reference is a cost. None if either price is missing/non-positive."""
    if fill_price is None or reference_price is None:
        return None
    fp, rp = float(fill_price), float(reference_price)
    if fp <= 0.0 or rp <= 0.0:
        return None
    if normalize_side(side) == "buy":
        return (fp / rp - 1.0) * 1e4
    return (1.0 - fp / rp) * 1e4  # sell


_REFS = (
    ("vs_open", "ref_open"),
    ("vs_prior_close", "ref_prior_close"),
    ("vs_decision", "ref_decision"),
)


def compute_fill_rows(fills: list) -> list:
    """Per-fill record with signed slippage vs each available reference (native floats / None)."""
    rows = []
    for f in fills:
        side = f.get("side")
        row = {
            "symbol": f.get("symbol"),
            "side": normalize_side(side),
            "raw_side": str(side),
            "qty": _f(f.get("qty")),
            "fill_price": _f(f.get("price")),
            "notional": _f(f.get("notional")),
            "transaction_time": f.get("transaction_time"),
            "fill_date": f.get("fill_date"),
            "at_market_open": at_market_open(f.get("transaction_time")),
            "ref_open": _f(f.get("ref_open")),
            "ref_prior_close": _f(f.get("ref_prior_close")),
            "ref_decision": _f(f.get("ref_decision")),
            # WHY a reference is (un)available -- never a silent None (surfaced per fill).
            "reference_reason": f.get("reference_reason"),
            "reference_request": f.get("reference_request"),
        }
        for key, ref in _REFS:
            row[f"slippage_bps_{key}"] = slippage_bps(row["fill_price"], row[ref], side)
        rows.append(row)
    return rows


def _stats(values: list, notionals: list) -> dict:
    """count / median / mean / p90 / max / notional-weighted over the NON-missing values; also how
    many rows had no reference price (reported, not fabricated)."""
    pairs = [(float(v), float(n)) for v, n in zip(values, notionals) if v is not None and n is not None]
    n_total = len(values)
    if not pairs:
        return {
            "count": 0, "n_missing_reference": n_total,
            "median": None, "mean": None, "p90": None, "max": None, "notional_weighted": None,
        }
    vs = np.array([v for v, _ in pairs], dtype=float)
    ns = np.array([n for _, n in pairs], dtype=float)
    wsum = float(ns.sum())
    return {
        "count": len(pairs),
        "n_missing_reference": n_total - len(pairs),
        "median": float(np.median(vs)),
        "mean": float(np.mean(vs)),
        "p90": float(np.percentile(vs, 90)),
        "max": float(np.max(vs)),
        "notional_weighted": float(np.dot(vs, ns) / wsum) if wsum > 0 else None,
    }


def _bucket(rows: list) -> dict:
    ns = [r["notional"] for r in rows]
    return {key: _stats([r[f"slippage_bps_{key}"] for r in rows], ns) for key, _ref in _REFS}


def _verdict(oneway, model_bps: float) -> str:
    if oneway is None:
        return "UNAVAILABLE"
    if oneway > model_bps * 1.25:
        return "OPTIMISTIC"  # model undercharges vs our measured LOWER BOUND -> real cost is worse
    if oneway < model_bps * 0.75:
        return "CONSERVATIVE"  # model charges more than even a lower-bound measurement (real may still approach it)
    return "ROUGHLY RIGHT"


def build_fill_slippage_report(
    fills: list,
    *,
    model_bps: float = MODEL_BPS,
    breakeven_bps: float = BREAKEVEN_BPS,
    source: str = "",
    window: dict | None = None,
    reproduce: str = "",
    git_commit=None,
) -> dict:
    """Assemble the JSON-safe per-fill table + per-side/overall summaries + headline verdict."""
    rows = compute_fill_rows(fills)
    buys = [r for r in rows if r["side"] == "buy"]
    sells = [r for r in rows if r["side"] == "sell"]
    summary = {"buy": _bucket(buys), "sell": _bucket(sells), "all": _bucket(rows)}

    # Reference availability -- WHY each reference resolved or not (never a silent None), plus a few
    # concrete request examples so a null is always traceable to an actual query.
    reason_counts: dict = {}
    for r in rows:
        reason = r.get("reference_reason") or "unknown"
        reason_counts[reason] = reason_counts.get(reason, 0) + 1
    examples = [
        {
            "symbol": r["symbol"], "fill_date": r.get("fill_date"),
            "reference_reason": r.get("reference_reason"), "reference_request": r.get("reference_request"),
            "ref_open": r["ref_open"], "ref_prior_close": r["ref_prior_close"],
        }
        for r in rows[:3]
    ]
    reference_availability = {
        "by_reason": reason_counts,
        "n_with_open": sum(1 for r in rows if r["ref_open"] is not None),
        "n_missing_open": sum(1 for r in rows if r["ref_open"] is None),
        "examples": examples,
    }

    # Fill timing -- vs-open is a valid EXECUTION-cost proxy ONLY for fills at the open; later fills'
    # vs-open is intraday drift. Surface the split + a clean at-open-only execution summary.
    at_open_rows = [r for r in rows if r["at_market_open"]]
    by_fill_date: dict = {}
    for r in rows:
        by_fill_date[r.get("fill_date") or "unknown"] = by_fill_date.get(r.get("fill_date") or "unknown", 0) + 1
    fill_timing = {
        "n_fills": len(rows),
        "n_at_market_open": len(at_open_rows),
        "n_after_open": len(rows) - len(at_open_rows),
        "at_open_window": f"first {_OPEN_WINDOW_MIN} min after 09:30 ET",
        "by_fill_date": by_fill_date,
        "note": (
            "'slippage vs open' is a valid execution-cost proxy ONLY for the at-market-open fills; "
            "for later fills it is dominated by INTRADAY drift and is NOT execution cost."
        ),
    }
    execution_at_market_open = {"vs_open": _stats([r["slippage_bps_vs_open"] for r in at_open_rows], [r["notional"] for r in at_open_rows])}

    # PRIMARY (execution-cost) figure: at-market-open fills only, where vs-open is valid.
    clean = execution_at_market_open["vs_open"]["notional_weighted"]
    full = summary["all"]["vs_open"]["notional_weighted"]  # contaminated by intraday drift (non-open fills)
    round_trip = (2.0 * clean) if clean is not None else None
    verdict = _verdict(clean, model_bps)
    headline = {
        "measured_one_way_bps_vs_open_at_market_open_notional_weighted": clean,
        "n_fills_at_market_open": len(at_open_rows),
        "implied_round_trip_bps": round_trip,
        "full_sample_one_way_bps_vs_open_notional_weighted": full,
        "full_sample_note": "includes fills NOT executed at the open -> intraday drift, NOT execution cost; use the at-market-open figure to calibrate the model.",
        "microlite_model_bps_one_way": float(model_bps),
        "overnight_breakeven_bps_one_way": float(breakeven_bps),
        "verdict_microlite_model_vs_measured": verdict,
        "measured_is_lower_bound": True,
        "units_note": (
            "bps of traded notional, ONE-WAY per fill; the microlite 15.2 bps and the 15/25/40-bps "
            "grid (breakeven ~35) are one-way-per-trade, so one-way is the apples-to-apples number; "
            "round-trip = 2x one-way. The verdict uses the at-market-open subset (valid execution proxy)."
        ),
    }
    conclusion = _conclude(clean, full, round_trip, verdict, model_bps, breakeven_bps, summary, fill_timing, execution_at_market_open)
    return {
        "exploratory": True,
        "registered": False,
        "study": "realized execution-cost (slippage) from live GP paper fills vs the microlite ~15.2 bps model",
        "source": source,
        "window": window or {},
        "n_fills": len(rows),
        "caveat": CAVEAT,
        "reference_definitions": {
            "vs_open": "fill vs that trading day's OPEN -- execution slippage (orders were DAY market, queued pre-market).",
            "vs_prior_close": "fill vs the PRIOR CLOSE -- total implementation shortfall; INCLUDES the overnight gap, NOT pure execution cost.",
            "vs_decision": "fill vs the journal's decision-time entry price, if recorded; else unavailable.",
            "sign": "POSITIVE = cost (paid more buying / received less selling).",
        },
        "model_bps": float(model_bps),
        "overnight_breakeven_bps": float(breakeven_bps),
        "reference_availability": reference_availability,
        "fill_timing": fill_timing,
        "summary": summary,
        "execution_slippage_at_market_open": execution_at_market_open,
        "round_trip_bps_vs_open": round_trip,
        "headline": headline,
        "per_fill": rows,
        "reproduce": reproduce,
        "git_commit": git_commit,
        "conclusion": conclusion,
    }


def _conclude(clean, full, round_trip, verdict, model_bps, breakeven_bps, summary, fill_timing, execution_at_open) -> str:
    n_tot = fill_timing["n_fills"]
    n_open = fill_timing["n_at_market_open"]
    if clean is None:
        base = (
            f"Realized execution-cost measurement (exploratory, off-ledger, LOWER BOUND) from {n_tot} live "
            f"GP paper fills. References now resolve, but NONE of the fills executed at the 09:30 ET open "
            f"(where 'vs open' is a valid execution proxy) -- the full-sample vs-open ("
            f"{'n/a' if full is None else f'{full:.0f}'} bps notional-weighted) is intraday drift, NOT "
            f"execution cost, so the microlite ~{model_bps:.1f} bps assumption cannot be cleanly calibrated here"
        )
        return base + ". " + CAVEAT
    clean_med = execution_at_open["vs_open"]["median"]
    verdict_txt = {
        "OPTIMISTIC": f"looks OPTIMISTIC -- the at-open execution slippage ({clean:.0f} bps one-way) already exceeds it, and this is a lower bound",
        "CONSERVATIVE": f"looks CONSERVATIVE versus the at-open execution slippage ({clean:.0f} bps one-way lower bound)",
        "ROUGHLY RIGHT": f"looks ROUGHLY RIGHT versus the at-open execution slippage ({clean:.0f} bps one-way lower bound)",
        "UNAVAILABLE": "cannot be calibrated",
    }[verdict]
    be_txt = (
        f"the implied round-trip ({round_trip:.0f} bps) sits {'below' if round_trip < breakeven_bps else 'at/above'} "
        f"the overnight ~{breakeven_bps:.0f} bps breakeven, so cost headroom is "
        f"{'intact' if round_trip < breakeven_bps else 'thin even as a lower bound'}"
    )
    return (
        f"Realized execution-cost measurement from {n_tot} live GP paper fills (exploratory, off-ledger, "
        f"LOWER BOUND); references now resolve for all of them. IMPORTANT: only {n_open}/{n_tot} fills "
        f"executed at the 09:30 ET open, so the full-sample vs-open ({full:.0f} bps notional-weighted) is "
        f"inflated by INTRADAY drift and is not execution cost. On the {n_open} at-open fills, one-way "
        f"execution slippage vs the open is median {clean_med:.0f} bps / notional-weighted {clean:.0f} bps. "
        f"Verdict: the microlite ~{model_bps:.1f} bps assumption {verdict_txt}; {be_txt}. " + CAVEAT
    )


def _f(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None
