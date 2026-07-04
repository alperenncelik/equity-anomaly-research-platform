"""peadbt/market_adjusted.py — OFFLINE, dev-only MARKET-ADJUSTED diagnostics for the
event-driven PEAD book. Answers ONE question: is the PEAD long edge real
idiosyncratic post-earnings drift, or just bull-market beta (2022-2026 was a bull
regime)? Beta ≈ 0 in the walk-forward is supportive; these two diagnostics settle it.

This is a DIAGNOSTIC, not a gate — there are NO pre-registered thresholds here and it
does NOT touch the walk-forward verdict logic. It REUSES peadbt.events (entry timing,
gated surprises) and a point-in-time price provider (get_closes_asof — no look-ahead);
the live pipeline is untouched.

Two diagnostics
---------------
1. DOWN-MARKET SPLIT: condition the book's daily returns on SPY's sign. The book is
   the EQUAL-WEIGHT mean of each live position's daily return (equal weight ==
   diversified --notional-pct sizing in return space; scale-invariant). If it still
   makes money on SPY-DOWN days / SPY-NEGATIVE months, the edge is not pure beta.
2. PER-EVENT CAR: for each event's hold window, abnormal return = stock return −
   SPY return over the SAME window (market-adjusted; plus a trailing-beta-adjusted
   variant). Signed by the surprise direction and averaged by direction × hold. If
   the drift stays positive after removing the market, it is idiosyncratic.

Pure helpers (bucket_by_spy_sign / monthly_split / car_aggregate / trailing_beta)
are network-free and unit-tested; MarketAdjustedAnalysis wires them to the price
provider. Native floats / JSON-safe (undefined → None); missing data is skipped and
counted, never fabricated.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date
from typing import Optional

import numpy as np

from analytics import metrics as M
from peadbt.events import EarningsEvent, entry_index

log = logging.getLogger(__name__)

MARK_LOOKBACK = 5  # trailing closes requested per as-of mark; take the last (≤ D)
DEFAULT_BETA_WINDOW = 60  # trailing trading days for the per-event beta estimate
DEFAULT_HOLDS = (10, 20, 40, 60)
DEFAULT_BOOK_HOLD = 40  # representative hold for the daily-book down-market split


# ── pure return helpers ───────────────────────────────────────────────────────


def _daily_returns(closes) -> list[float]:
    """Simple daily returns from a close series; [] if < 2 valid points."""
    c = [float(x) for x in closes if x is not None]
    if len(c) < 2:
        return []
    return [c[i] / c[i - 1] - 1.0 for i in range(1, len(c)) if c[i - 1] > 0]


def trailing_beta(stock_rets, spy_rets, min_obs: int = 20) -> Optional[float]:
    """OLS beta of stock daily returns on SPY daily returns (aligned from the end).
    None when < min_obs overlapping points or SPY has zero variance — never guessed."""
    n = min(len(stock_rets), len(spy_rets))
    if n < min_obs:
        return None
    x = np.asarray(spy_rets[-n:], dtype=float)
    y = np.asarray(stock_rets[-n:], dtype=float)
    var = float(np.var(x))
    if var <= 0:
        return None
    cov = float(np.cov(x, y, ddof=0)[0, 1])
    return cov / var


def _series_stats(rets) -> dict:
    """n / mean daily / annualized Sharpe / hit-rate for a daily-return sample.
    Sharpe reuses analytics.metrics (None below its min-obs) — no re-implementation."""
    a = [float(x) for x in rets]
    n = len(a)
    if n == 0:
        return {"n": 0, "mean": None, "ann_return": None, "sharpe": None, "hit_rate": None}
    mean = float(np.mean(a))
    return {
        "n": n,
        "mean": mean,
        "ann_return": mean * M.TRADING_DAYS,
        "sharpe": M.sharpe(a),
        "hit_rate": float(sum(1 for x in a if x > 0) / n),
    }


def bucket_by_spy_sign(book_rets, spy_rets) -> dict:
    """Split aligned daily book returns by SPY sign → stats per bucket. PURE."""
    book = [float(b) for b in book_rets]
    spy = [float(s) for s in spy_rets]
    if len(book) != len(spy):
        raise ValueError("book and spy return series must be the same length")
    up = [b for b, s in zip(book, spy) if s > 0]
    down = [b for b, s in zip(book, spy) if s < 0]
    flat = [b for b, s in zip(book, spy) if s == 0]
    return {
        "all": _series_stats(book),
        "spy_up_days": _series_stats(up),
        "spy_down_days": _series_stats(down),
        "spy_flat_days": _series_stats(flat),
    }


def monthly_split(dates_iso, book_rets, spy_rets) -> dict:
    """Compound daily book/SPY returns into calendar months, then split months by
    SPY's monthly sign. PURE. Answers 'does the book make money in down months?'."""
    by_month: dict[str, dict[str, list[float]]] = defaultdict(lambda: {"book": [], "spy": []})
    for d, b, s in zip(dates_iso, book_rets, spy_rets):
        ym = str(d)[:7]
        by_month[ym]["book"].append(float(b))
        by_month[ym]["spy"].append(float(s))

    months = []
    for ym in sorted(by_month):
        b = by_month[ym]["book"]
        s = by_month[ym]["spy"]
        months.append(
            {
                "month": ym,
                "book": float(np.prod([1.0 + x for x in b]) - 1.0),
                "spy": float(np.prod([1.0 + x for x in s]) - 1.0),
            }
        )

    def _mstats(vals) -> dict:
        if not vals:
            return {"n": 0, "mean": None, "hit_rate": None}
        return {
            "n": len(vals),
            "mean": float(np.mean(vals)),
            "hit_rate": float(sum(1 for x in vals if x > 0) / len(vals)),
        }

    neg = [m["book"] for m in months if m["spy"] < 0]
    pos = [m["book"] for m in months if m["spy"] >= 0]
    return {
        "n_months": len(months),
        "spy_negative_months": _mstats(neg),
        "spy_positive_months": _mstats(pos),
        "months": months,
    }


def _car_group(items: list[dict]) -> dict:
    """Aggregate one (hold, direction) bucket of per-event CAR rows. PURE."""

    def stat(key: str) -> dict:
        vals = [r[key] for r in items if r.get(key) is not None]
        if not vals:
            return {"n": 0, "mean": None, "median": None, "t_stat": None, "pct_pos": None}
        a = np.asarray(vals, dtype=float)
        n = len(a)
        mean = float(a.mean())
        std = float(a.std(ddof=1)) if n > 1 else 0.0
        t = float(mean / (std / np.sqrt(n))) if std > 0 else None
        return {
            "n": n,
            "mean": mean,
            "median": float(np.median(a)),
            "t_stat": t,
            "pct_pos": float((a > 0).mean()),
        }

    return {
        "n_events": len(items),
        "raw": stat("signed_raw"),  # signed drift, NO market adjustment
        "market_adj": stat("signed_madj"),  # signed drift − SPY (beta=1)
        "beta_adj": stat("signed_betaadj"),  # signed drift − trailing-beta·SPY
    }


def car_aggregate(rows: list[dict]) -> dict:
    """Group per-event CAR rows by hold, then by direction (long/short/all). PURE."""
    holds = sorted({r["hold"] for r in rows})
    by_hold: dict[int, dict] = {}
    for h in holds:
        hs = [r for r in rows if r["hold"] == h]
        by_hold[h] = {
            "long": _car_group([r for r in hs if r["direction"] == "long"]),
            "short": _car_group([r for r in hs if r["direction"] == "short"]),
            "all": _car_group(hs),
        }
    return {"holds": list(holds), "by_hold": by_hold, "n_rows": len(rows)}


# ── price-driven orchestration ────────────────────────────────────────────────


class MarketAdjustedAnalysis:
    """Wires the pure diagnostics to a point-in-time price provider (any object with
    get_closes_asof(ticker, date, lookback) → list[float]). Reuses peadbt entry
    timing. No look-ahead: every price is a close on/before the business day used."""

    def __init__(
        self,
        market_data,
        events: list[EarningsEvent],
        dates: list[date],
        benchmark: str = "SPY",
        book_hold: int = DEFAULT_BOOK_HOLD,
        car_holds=DEFAULT_HOLDS,
        beta_window: int = DEFAULT_BETA_WINDOW,
        surprise_threshold: float = 0.0,
        compute_beta: bool = True,
    ) -> None:
        self.md = market_data
        self.events = list(events)
        self.dates = list(dates)
        self.benchmark = benchmark
        self.book_hold = int(book_hold)
        self.car_holds = tuple(int(h) for h in car_holds)
        self.beta_window = int(beta_window)
        self.threshold = float(surprise_threshold)
        # The trailing-beta-adjusted CAR variant needs lookback-`beta_window` history
        # per event (novel cache keys). Toggle off to skip that fetch storm — the
        # primary market-adj (beta=1) uses only the already-cached entry/exit closes.
        self.compute_beta = bool(compute_beta)
        self._close_memo: dict[tuple[str, int], Optional[float]] = {}
        self._beta_memo: dict[tuple[str, int], Optional[float]] = {}

    # close on/before dates[i] (point-in-time; None when unavailable), memoized.
    def _close(self, ticker: str, i: int) -> Optional[float]:
        key = (ticker, i)
        if key not in self._close_memo:
            closes = self.md.get_closes_asof(ticker, self.dates[i], MARK_LOOKBACK)
            self._close_memo[key] = float(closes[-1]) if closes else None
        return self._close_memo[key]

    def _entry_idx(self, e: EarningsEvent) -> Optional[int]:
        idx = entry_index(e.report_date, e.before_market, self.dates)
        if idx is None or idx >= len(self.dates) - 1:  # last-day entries un-enterable
            return None
        return idx

    def _trailing_beta(self, ticker: str, ei: int) -> Optional[float]:
        if not self.compute_beta:
            return None
        key = (ticker, ei)
        if key not in self._beta_memo:
            n = self.beta_window + 5
            sc = self.md.get_closes_asof(ticker, self.dates[ei], n)
            bc = self.md.get_closes_asof(self.benchmark, self.dates[ei], n)
            self._beta_memo[key] = trailing_beta(_daily_returns(sc), _daily_returns(bc))
        return self._beta_memo[key]

    # ── diagnostic 2: per-event CAR across holds ─────────────────────────────
    def _car_rows(self) -> tuple[list[dict], int]:
        rows: list[dict] = []
        skipped = 0
        for e in self.events:
            if abs(e.surprise) <= self.threshold:
                continue
            ei = self._entry_idx(e)
            if ei is None:
                skipped += 1
                continue
            dir_ = 1 if e.surprise > 0 else -1
            side = "long" if dir_ > 0 else "short"
            entry_c = self._close(e.ticker, ei)
            spy_entry = self._close(self.benchmark, ei)
            if not entry_c or not spy_entry or entry_c <= 0 or spy_entry <= 0:
                skipped += 1
                continue
            beta = self._trailing_beta(e.ticker, ei)
            for h in self.car_holds:
                xi = min(ei + h, len(self.dates) - 1)
                if xi <= ei:
                    continue
                exit_c = self._close(e.ticker, xi)
                spy_exit = self._close(self.benchmark, xi)
                if not exit_c or not spy_exit or spy_exit <= 0:
                    continue
                sret = exit_c / entry_c - 1.0
                mret = spy_exit / spy_entry - 1.0
                rows.append(
                    {
                        "hold": h,
                        "direction": side,
                        "signed_raw": dir_ * sret,
                        "signed_madj": dir_ * (sret - mret),
                        "signed_betaadj": (
                            dir_ * (sret - beta * mret) if beta is not None else None
                        ),
                    }
                )
        return rows, skipped

    # ── diagnostic 1: equal-weight daily book, conditioned on SPY ────────────
    def _daily_book(self, hold: int) -> tuple[list[str], list[float], list[float]]:
        per_day: dict[int, list[float]] = defaultdict(list)
        for e in self.events:
            if abs(e.surprise) <= self.threshold:
                continue
            ei = self._entry_idx(e)
            if ei is None:
                continue
            dir_ = 1 if e.surprise > 0 else -1
            xi = min(ei + hold, len(self.dates) - 1)
            prev = self._close(e.ticker, ei)
            for t in range(ei + 1, xi + 1):
                cur = self._close(e.ticker, t)
                if prev and cur and prev > 0:
                    per_day[t].append(dir_ * (cur / prev - 1.0))
                if cur:
                    prev = cur
        dts: list[str] = []
        book: list[float] = []
        spy: list[float] = []
        for t in sorted(per_day):
            legs = per_day[t]
            if not legs:
                continue
            sc = self._close(self.benchmark, t)
            sp = self._close(self.benchmark, t - 1)
            if not sc or not sp or sp <= 0:
                continue
            dts.append(self.dates[t].isoformat())
            book.append(float(np.mean(legs)))
            spy.append(float(sc / sp - 1.0))
        return dts, book, spy

    def run(self) -> dict:
        car_rows, car_skipped = self._car_rows()
        dts, book, spy = self._daily_book(self.book_hold)
        return {
            "meta": {
                "n_events": len(self.events),
                "start": self.dates[0].isoformat() if self.dates else None,
                "end": self.dates[-1].isoformat() if self.dates else None,
                "benchmark": self.benchmark,
                "book_hold": self.book_hold,
                "car_holds": list(self.car_holds),
                "beta_window": self.beta_window,
                "compute_beta": self.compute_beta,
                "surprise_threshold": self.threshold,
                "car_rows": len(car_rows),
                "car_skipped_events": car_skipped,
                "book_days": len(book),
            },
            "down_market": {
                "daily": bucket_by_spy_sign(book, spy),
                "monthly": monthly_split(dts, book, spy),
            },
            "car": car_aggregate(car_rows),
        }
