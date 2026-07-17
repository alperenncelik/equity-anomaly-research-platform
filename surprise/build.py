"""surprise/build.py -- coverage diagnostic + per-event composite scoring -> quintile direction.

PURE (no network): consumes raw EODHD earnings rows / gated events + a fundpanel and produces
(a) the coverage diagnostic (how much the revenue-consensus leg actually adds vs the always-
available gross-profit-surprise leg) and (b) engine-ready SignedEvents whose `surprise` encodes
the PRE-DECLARED quintile direction: LONG the top-quintile composite, SHORT the bottom-quintile
(+1 / -1 / 0), so the peadmc engine (threshold 0.5) opens the standard PEAD long/short book.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

from cashprof.portfolio import cross_sectional_zscore
from cashprof.scorers import pit_visible_rows
from surprise.signal import DEFAULT_MIN_PRIOR, composite, gross_profit_surprise, revenue_surprise


@dataclass
class SignedEvent:
    """Minimal engine-compatible event (peadmc.PeadMcBacktester reads .surprise, .report_date,
    .before_market). `surprise` here is the quintile direction sign, NOT an EPS surprise."""

    ticker: str
    report_date: date
    before_market: bool
    surprise: float  # +1 long (top quintile), -1 short (bottom quintile), 0 no position


def _present(row: dict, field: str) -> bool:
    v = row.get(field)
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _frac(a: int, b: int) -> float:
    return float(a / b) if b else 0.0


def _size_and_gp_history(fund_panel, ticker: str, as_of_iso: str):
    """(size proxy = latest total_assets, ascending gross_profit history incl. quarter q) as of
    the announcement -- PIT-visible rows only (nothing filed after the event)."""
    rows = pit_visible_rows(fund_panel, ticker, as_of_iso)
    if not rows:
        return None, []
    size = rows[-1].get("total_assets")
    return size, [r.get("gross_profit") for r in rows]


def coverage_diagnostic(raw_rows_by_ticker: dict, fund_panel, min_prior: int = DEFAULT_MIN_PRIOR) -> dict:
    """Over the raw earnings events, the fraction with (a) revenue actual + revenue consensus,
    (b) EPS actual + consensus, (c) a computable gross-profit surprise (>= min_prior prior
    quarters + positive size). Shows how much the revenue leg adds vs the GP leg."""
    n = eps = rev = gp = 0
    for ticker, rows in raw_rows_by_ticker.items():
        for row in rows or []:
            n += 1
            eps += int(_present(row, "actual_eps") and _present(row, "consensus_eps"))
            rev += int(_present(row, "revenue_actual") and _present(row, "revenue_estimate"))
            rd = row.get("report_date")
            size, gp_hist = _size_and_gp_history(fund_panel, ticker, str(rd)) if rd else (None, [])
            gp += int(gross_profit_surprise(gp_hist, size, min_prior=min_prior) is not None)
    return {
        "n_events": n,
        "eps_actual_and_consensus_frac": _frac(eps, n),
        "revenue_actual_and_consensus_frac": _frac(rev, n),
        "gross_profit_surprise_computable_frac": _frac(gp, n),
        "note": (
            "revenue_actual_and_consensus_frac ~ 0 means the SURGE (revenue-surprise) leg is "
            "not implementable on EODHD; the composite reduces to SUGP where that is the case."
        ),
    }


def _quintile_directions(values: dict) -> dict:
    """{key: +1/-1/0} by empirical top/bottom quintile (p80/p20) of `values`."""
    if not values:
        return {}
    xs = sorted(values.values())
    n = len(xs)
    p80 = xs[min(n - 1, int(math.ceil(0.8 * (n - 1))))]
    p20 = xs[max(0, int(math.floor(0.2 * (n - 1))))]
    out = {}
    for k, v in values.items():
        out[k] = 1 if v >= p80 else (-1 if v <= p20 else 0)
    return out


def build_signed_events(
    events,
    fund_panel,
    revenue_of: dict | None = None,
    *,
    min_prior: int = DEFAULT_MIN_PRIOR,
    w_sugp: float = 0.5,
    w_surge: float = 0.5,
):
    """From EPS-gated events + a fundpanel, compute per-event SUGP (+ SURGE where a revenue
    consensus is supplied via `revenue_of[(ticker, report_date_iso)] = (actual, consensus)`),
    cross-sectionally z-score each leg, form the composite, and assign the PRE-DECLARED quintile
    direction. Returns (composite_events, eps_events, presence). eps_events reuse the SAME
    machinery on the events' own EPS surprise, for the EPS-PEAD comparison book."""
    revenue_of = revenue_of or {}
    sugp_raw, surge_raw, eps_raw = {}, {}, {}
    for i, e in enumerate(events):
        as_of = e.report_date.isoformat()
        size, gp_hist = _size_and_gp_history(fund_panel, e.ticker, as_of)
        g = gross_profit_surprise(gp_hist, size, min_prior=min_prior)
        if g is not None:
            sugp_raw[i] = g
        rev = revenue_of.get((e.ticker, as_of))
        if rev is not None:
            r = revenue_surprise(rev[0], rev[1], size)
            if r is not None:
                surge_raw[i] = r
        eps_raw[i] = float(e.surprise)  # EPS surprise from build_events

    sugp_z = cross_sectional_zscore(sugp_raw)
    surge_z = cross_sectional_zscore(surge_raw)
    comp = {}
    for i in range(len(events)):
        c = composite(sugp_z.get(i), surge_z.get(i), w_sugp, w_surge)
        if c is not None:
            comp[i] = c

    comp_dir = _quintile_directions(comp)
    eps_dir = _quintile_directions(eps_raw)
    composite_events = [
        SignedEvent(events[i].ticker, events[i].report_date, events[i].before_market, float(comp_dir[i]))
        for i in comp_dir
    ]
    eps_events = [
        SignedEvent(events[i].ticker, events[i].report_date, events[i].before_market, float(eps_dir[i]))
        for i in eps_dir
    ]
    n = len(events)
    presence = {
        "n_events": n,
        "sugp_present_frac": _frac(len(sugp_raw), n),
        "surge_present_frac": _frac(len(surge_raw), n),
        "composite_present_frac": _frac(len(comp), n),
        "n_long": sum(1 for v in comp_dir.values() if v > 0),
        "n_short": sum(1 for v in comp_dir.values() if v < 0),
    }
    return composite_events, eps_events, presence
