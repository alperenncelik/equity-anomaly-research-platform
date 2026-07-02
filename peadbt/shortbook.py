"""peadbt/shortbook.py — OFFLINE, dev-only SHORT-SIDE PEAD constructions.

Job-3/4 established: the PEAD LONG book is bull beta (hedged NO-GO), and the only
genuine idiosyncratic drift is on the SHORT side (negative-surprise names underperform
the market; market-adj CAR ≈ +1.35–1.48% at hold 40/60, t ≈ +5). This module tests
whether that short drift is a DEPLOYABLE MARKET-NEUTRAL edge.

Additive: it consumes a COMPLETED PEADWalkForwardResult (run with a single fixed combo)
and reuses that result's per-fold long/short SUB-BOOKS + the WF's pure hedge helpers.
The existing WF verdict / long-book behavior is untouched.

Two constructions, each net of a DISCLOSED short-financing haircut:
  1. SHORT-ONLY + SPY hedge — short negative-surprise names, long SPY to neutralize the
     (net-short) beta. Isolates the short alpha. Headline = market-neutral, net borrow.
  2. DOLLAR-NEUTRAL long/short — $½ long positive-surprise + $½ short negative-surprise
     (equal dollars → net-zero). The longs have NEGATIVE market-adj drift and DRAG;
     that is reported, not hidden.

Verdicts use the SAME pre-registered thresholds as the WF (evaluate_verdict). PF is
daily-P&L based (these overlays are not discrete round-trips). Native floats /
JSON-safe; missing prices → 0 hedge/return that step (never fabricated).
"""

from __future__ import annotations

from typing import Callable, Optional

from analytics import metrics as M
from peadbt.market_adjusted import trailing_beta
from peadbt.walkforward import (
    DEFAULT_MAX_DD,
    _stitch,
    daily_profit_factor,
    evaluate_verdict,
    hedged_equity,
    net_exposure_series,
)

# A flat annualized borrow/short-financing rate (bps on short notional). 50 bps is a
# reasonable-to-conservative assumption for LIQUID large-caps; HARD-TO-BORROW names run
# far higher (300+ bps) — a capacity caveat, not modeled here. Overridable via a flag.
DEFAULT_BORROW_BPS = 50.0


# ── pure helpers ──────────────────────────────────────────────────────────────


def gross_side_notional(dates: list[str], trips: list[dict], side: str) -> list[float]:
    """Gross entry-notional ($) of `side` legs live on each date (≥ 0). PURE."""
    out: list[float] = []
    for d in dates:
        g = 0.0
        for t in trips:
            if t.get("side") == side and t["entry_date"] <= d <= t["exit_date"]:
                g += float(t.get("entry_notional") or 0.0)
        out.append(g)
    return out


def apply_borrow_haircut(
    dates: list[str], equity: list[float], gross_short: list[float], borrow_bps: float
) -> list[float]:
    """Subtract a daily borrow cost = gross_short(prev) · (borrow_bps/1e4)/252 from an
    equity curve — a flat, DISCLOSED short-financing haircut. PURE; borrow_bps=0 →
    the curve is returned unchanged (float-copied)."""
    if not dates:
        return [float(x) for x in equity]
    daily = (float(borrow_bps) / 1e4) / M.TRADING_DAYS
    out = [float(equity[0])]
    for i in range(1, len(dates)):
        incr = float(equity[i] - equity[i - 1])
        borrow = float(gross_short[i - 1]) * daily
        out.append(out[-1] + incr - borrow)
    return out


def per_dollar_returns(dates: list[str], equity: list[float], gross: list[float]) -> list[float]:
    """Daily P&L per $1 of that leg's gross exposure (0 when the leg is flat). Length ==
    len(dates), first entry 0. PURE — the building block for dollar-neutral weighting."""
    out = [0.0]
    for i in range(1, len(dates)):
        pnl = float(equity[i] - equity[i - 1])
        g = float(gross[i - 1])
        out.append(pnl / g if g > 0 else 0.0)
    return out


def dollar_neutral_equity(
    dates: list[str],
    long_equity: list[float],
    long_gross: list[float],
    short_equity: list[float],
    short_gross: list[float],
    capital: float,
    borrow_bps: float = 0.0,
) -> list[float]:
    """A DOLLAR-NEUTRAL book: $½·capital long the long-book + $½·capital short the
    short-book (equal dollars → net-zero market exposure), driven by each leg's
    per-dollar return. Borrow applies to the short half only. PURE."""
    long_pd = per_dollar_returns(dates, long_equity, long_gross)
    short_pd = per_dollar_returns(dates, short_equity, short_gross)
    daily_borrow = (float(borrow_bps) / 1e4) / M.TRADING_DAYS
    half = 0.5 * float(capital)
    eq = [float(capital)]
    for i in range(1, len(dates)):
        pnl = half * long_pd[i] + half * short_pd[i]
        borrow = half * daily_borrow if short_gross[i - 1] > 0 else 0.0
        eq.append(eq[-1] + pnl - borrow)
    return eq


def _seg_summary(
    capital: float,
    segments: list[tuple[list[str], list[float]]],
    n_pos: int,
    n_folds: int,
    spy_returns_fn: Optional[Callable[[list[str]], list[float]]] = None,
) -> tuple[dict, list[str], list[float]]:
    """Stitch per-fold equity segments → headline metrics (net Sharpe / return / maxDD /
    daily-PF / %positive windows / beta). Reuses analytics + the WF stitch."""
    dates, eq = _stitch(capital, segments)
    blank = {
        "net_sharpe": None,
        "sortino": None,
        "net_return": None,
        "max_drawdown": None,
        "profit_factor": None,
        "pct_positive_windows": None,
        "n_oos_days": len(dates),
        "final_equity": None,
        "beta": None,
    }
    if len(eq) < 2:
        return blank, dates, eq
    ret = M.daily_return(eq)
    summary = {
        "net_sharpe": M.sharpe(ret),
        "sortino": M.sortino(ret),
        "net_return": M.total_return(eq),
        "max_drawdown": M.max_drawdown(eq),
        "profit_factor": daily_profit_factor(eq),
        "pct_positive_windows": (100.0 * n_pos / n_folds) if n_folds else None,
        "n_oos_days": len(dates),
        "final_equity": float(eq[-1]),
        "beta": None,
    }
    if spy_returns_fn is not None:
        summary["beta"] = trailing_beta([float(x) for x in ret], spy_returns_fn(dates))
    return summary, dates, eq


def _pos(eq: list[float], capital: float) -> bool:
    return bool(eq) and (eq[-1] / capital - 1.0) > 0.0


# ── construction builders (consume a completed WF result) ─────────────────────


def build_short_only(res, spy_close_fn, spy_returns_fn, capital, borrow_bps, max_dd):
    """Construction 1: short-only book of negative-surprise names, SPY-hedged to
    neutralize the net-short beta, net of the borrow haircut (the HEADLINE)."""
    n_folds = len(res.folds)
    seg_book, seg_book_b, seg_mn = [], [], []
    n_pos_book = n_pos_bb = n_pos_mn = 0
    n_short_trades = 0
    for fr in res.folds:
        dates, book, trips = fr.short_dates, fr.short_equity_net, fr.short_round_trips
        n_short_trades += len(trips)
        if len(dates) < 2:
            continue
        gshort = gross_side_notional(dates, trips, "short")
        exp = net_exposure_series(dates, trips)  # net short (≤ 0)
        spy_closes = [spy_close_fn(d) for d in dates]
        hedged = hedged_equity(dates, book, exp, spy_closes, capital)  # + long SPY
        book_b = apply_borrow_haircut(dates, book, gshort, borrow_bps)
        mn = apply_borrow_haircut(dates, hedged, gshort, borrow_bps)
        seg_book.append((dates, book))
        seg_book_b.append((dates, book_b))
        seg_mn.append((dates, mn))
        n_pos_book += _pos(book, capital)
        n_pos_bb += _pos(book_b, capital)
        n_pos_mn += _pos(mn, capital)

    gross, _, _ = _seg_summary(capital, seg_book, n_pos_book, n_folds, spy_returns_fn)
    net_b, _, _ = _seg_summary(capital, seg_book_b, n_pos_bb, n_folds, spy_returns_fn)
    mn_sum, mn_dates, mn_eq = _seg_summary(capital, seg_mn, n_pos_mn, n_folds, spy_returns_fn)
    return {
        "n_short_trades": n_short_trades,
        "n_windows": n_folds,
        "gross_of_borrow_market_exposed": gross,
        "net_of_borrow_market_exposed": net_b,
        "market_neutral": mn_sum,  # HEADLINE (SPY-hedged + net borrow)
        "verdict": evaluate_verdict(mn_sum, max_dd),
        "_headline_dates": mn_dates,
        "_headline_equity": mn_eq,
    }


def build_dollar_neutral(res, spy_returns_fn, capital, borrow_bps, max_dd):
    """Construction 2: dollar-neutral long/short — $½ long + $½ short (net-zero). The
    long leg's negative market-adj drift DRAGS; reported, not dropped."""
    n_folds = len(res.folds)
    seg, seg_b = [], []
    n_pos = n_pos_b = 0
    n_long = n_short = 0
    for fr in res.folds:
        dates = fr.long_dates  # == short_dates (same hold/run range)
        if len(dates) < 2 or len(fr.short_dates) != len(dates):
            continue
        lg = gross_side_notional(dates, fr.long_round_trips, "long")
        sg = gross_side_notional(dates, fr.short_round_trips, "short")
        n_long += len(fr.long_round_trips)
        n_short += len(fr.short_round_trips)
        dn = dollar_neutral_equity(
            dates, fr.long_equity_net, lg, fr.short_equity_net, sg, capital, 0.0
        )
        dn_b = dollar_neutral_equity(
            dates, fr.long_equity_net, lg, fr.short_equity_net, sg, capital, borrow_bps
        )
        seg.append((dates, dn))
        seg_b.append((dates, dn_b))
        n_pos += _pos(dn, capital)
        n_pos_b += _pos(dn_b, capital)

    gross, _, _ = _seg_summary(capital, seg, n_pos, n_folds, spy_returns_fn)
    net_b, dn_dates, dn_eq = _seg_summary(capital, seg_b, n_pos_b, n_folds, spy_returns_fn)
    return {
        "n_long_trades": n_long,
        "n_short_trades": n_short,
        "n_windows": n_folds,
        "gross_of_borrow": gross,
        "net_of_borrow": net_b,  # HEADLINE (dollar-neutral is market-neutral by construction)
        "verdict": evaluate_verdict(net_b, max_dd),
        "_headline_dates": dn_dates,
        "_headline_equity": dn_eq,
    }


def build_constructions(
    res, spy_close_fn, spy_returns_fn, capital, borrow_bps, max_dd=DEFAULT_MAX_DD
):
    """Both constructions from one completed WF result."""
    return {
        "borrow_bps": float(borrow_bps),
        "short_only": build_short_only(
            res, spy_close_fn, spy_returns_fn, capital, borrow_bps, max_dd
        ),
        "dollar_neutral": build_dollar_neutral(res, spy_returns_fn, capital, borrow_bps, max_dd),
    }
