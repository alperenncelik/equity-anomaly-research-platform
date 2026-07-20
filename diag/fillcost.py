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

import numpy as np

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
            "ref_open": _f(f.get("ref_open")),
            "ref_prior_close": _f(f.get("ref_prior_close")),
            "ref_decision": _f(f.get("ref_decision")),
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

    oneway = summary["all"]["vs_open"]["notional_weighted"]  # notional-weighted one-way vs the open
    round_trip = (2.0 * oneway) if oneway is not None else None
    verdict = _verdict(oneway, model_bps)
    headline = {
        "measured_one_way_bps_vs_open_notional_weighted": oneway,
        "implied_round_trip_bps": round_trip,
        "microlite_model_bps_one_way": float(model_bps),
        "overnight_breakeven_bps_one_way": float(breakeven_bps),
        "verdict_microlite_model_vs_measured": verdict,
        "measured_is_lower_bound": True,
        "units_note": (
            "bps of traded notional, ONE-WAY per fill; the microlite 15.2 bps and the 15/25/40-bps "
            "grid (breakeven ~35) are one-way-per-trade, so one-way is the apples-to-apples number; "
            "round-trip = 2x one-way."
        ),
    }
    conclusion = _conclude(oneway, round_trip, verdict, model_bps, breakeven_bps, summary, rows)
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
        "summary": summary,
        "round_trip_bps_vs_open": round_trip,
        "headline": headline,
        "per_fill": rows,
        "reproduce": reproduce,
        "git_commit": git_commit,
        "conclusion": conclusion,
    }


def _conclude(oneway, round_trip, verdict, model_bps, breakeven_bps, summary, rows) -> str:
    if oneway is None:
        return (
            "Realized execution-cost measurement (exploratory, off-ledger, LOWER BOUND): no fills had "
            "a usable open reference price, so the microlite ~15.2 bps assumption cannot be calibrated "
            "from this data. " + CAVEAT
        )
    nb = summary["all"]["vs_open"]["count"]
    med = summary["all"]["vs_open"]["median"]
    pc = summary["all"]["vs_prior_close"]["notional_weighted"]
    verdict_txt = {
        "OPTIMISTIC": (
            f"the microlite ~{model_bps:.1f} bps assumption looks OPTIMISTIC -- even this lower-bound "
            f"measurement ({oneway:.1f} bps one-way) already exceeds it, so real one-way cost is worse"
        ),
        "CONSERVATIVE": (
            f"the microlite ~{model_bps:.1f} bps assumption looks CONSERVATIVE relative to our measured "
            f"lower bound ({oneway:.1f} bps one-way), though real cost (with impact/queue) could still "
            "rise toward it"
        ),
        "ROUGHLY RIGHT": (
            f"the microlite ~{model_bps:.1f} bps assumption looks ROUGHLY RIGHT versus our measured "
            f"lower bound ({oneway:.1f} bps one-way)"
        ),
        "UNAVAILABLE": "the assumption cannot be calibrated from this data",
    }[verdict]
    if round_trip is not None and round_trip < breakeven_bps:
        be_txt = (
            f"the implied round-trip ({round_trip:.1f} bps) sits below the overnight ~{breakeven_bps:.0f} bps "
            "breakeven, so on this lower-bound evidence the signal's cost headroom is intact"
        )
    elif round_trip is not None:
        be_txt = (
            f"the implied round-trip ({round_trip:.1f} bps) is at/above the overnight ~{breakeven_bps:.0f} bps "
            "breakeven even as a lower bound, so cost headroom is thin"
        )
    else:
        be_txt = "round-trip is unavailable"
    return (
        f"Realized execution-cost measurement from {nb} live GP paper fills (exploratory, off-ledger, "
        f"LOWER BOUND). One-way slippage vs the open: median {med:.1f} bps, notional-weighted "
        f"{oneway:.1f} bps; vs prior close (incl. overnight gap, not pure execution) "
        f"{'n/a' if pc is None else f'{pc:.1f}'} bps. Verdict: {verdict_txt}; {be_txt}. " + CAVEAT
    )


def _f(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None
