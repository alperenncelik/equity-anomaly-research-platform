"""insiderbt/car.py -- per-event market-adjusted CAR rows for the cluster-buy study.

Aggregation is peadbt.market_adjusted.car_aggregate (imported, not reimplemented), so mean /
median / t-stat / %positive are computed exactly as PEAD's section-4 CAR table was. This module
only builds the per-event rows it consumes: {hold, direction, signed_raw, signed_madj,
signed_betaadj}.

ANCHORING (fixed before the run, stated because it is a real choice). The book fills at the
ADJUSTED OPEN of the entry day, so the CAR is anchored there too -- for BOTH legs: stock open ->
stock close at hold H, and SPY open on the SAME day -> SPY close at hold H. Anchoring the stock
at the open and SPY at the previous close would silently credit the book with one open-to-close
market move. Close-anchoring both would instead discard the day-one move the book actually buys
into. Same-anchor is the only choice that measures what the book captures.

A missing leg makes that row's value None and it is EXCLUDED from that statistic by
car_aggregate (which drops Nones) -- never zero-filled, which would pull the mean toward 0.
"""

from __future__ import annotations

from peadbt.market_adjusted import car_aggregate, trailing_beta

BETA_WINDOW = 120  # trading days of pre-entry history for the trailing-beta variant


def _cum_return(entry_px: float | None, exit_px: float | None) -> float | None:
    if entry_px is None or exit_px is None or entry_px <= 0:
        return None
    return float(exit_px) / float(entry_px) - 1.0


def build_car_rows(events, entry_index_of, dates, adj_open_on, adj_close_on, spy_open_on,
                   spy_close_on, holds, stock_rets_before=None, spy_rets_before=None) -> list[dict]:
    """One row per (event, hold).

    `entry_index_of(event) -> int | None` is the entry position in `dates` (the trading day
    strictly after the event date), so CAR and the book agree on the entry bar by construction.
    The `*_before` callables are optional and only feed the beta-adjusted variant; when absent
    that column is None for every row (reported as such, never faked).
    """
    rows: list[dict] = []
    for ev in events:
        i0 = entry_index_of(ev)
        if i0 is None:
            continue
        d0 = dates[i0]
        s_entry = adj_open_on(ev.ticker, d0)
        m_entry = spy_open_on(d0)
        beta = None
        if stock_rets_before is not None and spy_rets_before is not None:
            sr, mr = stock_rets_before(ev.ticker, d0, BETA_WINDOW), spy_rets_before(d0, BETA_WINDOW)
            if sr and mr:
                n = min(len(sr), len(mr))
                beta = trailing_beta(list(sr[-n:]), list(mr[-n:]))
        for h in holds:
            i1 = i0 + h
            if i1 >= len(dates):
                continue
            d1 = dates[i1]
            s_ret = _cum_return(s_entry, adj_close_on(ev.ticker, d1))
            m_ret = _cum_return(m_entry, spy_close_on(d1))
            madj = None if (s_ret is None or m_ret is None) else s_ret - m_ret
            betaadj = (None if (s_ret is None or m_ret is None or beta is None)
                       else s_ret - beta * m_ret)
            rows.append({
                "hold": int(h),
                "direction": "long",  # cluster BUYS only; there is no short leg in this study
                "ticker": ev.ticker,
                "entry_date": str(d0),
                "delisted_ever": bool(ev.delisted_ever),
                "signed_raw": s_ret,
                "signed_madj": madj,
                "signed_betaadj": betaadj,
            })
    return rows


def aggregate(rows: list[dict]) -> dict:
    """peadbt's grouping, verbatim."""
    return car_aggregate(rows)


def aggregate_subset(rows: list[dict], predicate) -> dict:
    return car_aggregate([r for r in rows if predicate(r)])
