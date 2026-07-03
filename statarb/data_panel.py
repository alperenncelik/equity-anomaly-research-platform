"""
statarb/data_panel.py — build the aligned price/returns PANEL (dates × tickers).

Unlike the pairs backtest (which pulls point-in-time closes per simulated day —
slow), the statarb book needs the whole cross-section, so we fetch each ticker's
FULL daily close history ONCE via MarketDataService.get_closes_asof(end, big
lookback). Reuse the on-disk DiskCachedPriceProvider (scripts wrap the service),
so the ~500 one-time fetches are cached and reruns are instant.

Alignment: MarketDataService returns bare closes (no dates), but all US equities
share one trading calendar and every series ends at the same last trading day
<= `end`, so right-aligning (trailing) is date-correct — a shorter series is
simply missing its EARLIEST dates, which are left-padded with NaN. The row date
axis is a business-day calendar ending at `end` (exchange holidays not modeled,
same approximation as backtest/engine.business_days — a disclosed cosmetic
limitation; metrics/benchmark use trailing return overlap, not calendar dates).

Missing data is handled HONESTLY: a ticker without a real close on a row is NaN,
never forward-filled or fabricated. A daily return is NaN if either endpoint is
NaN. Everything is native float64 (converted to python floats at the summary edge).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

from backtest.engine import business_days

log = logging.getLogger(__name__)


def _bdays_ending(end: date, count: int) -> list[date]:
    """The last `count` weekday dates on/before `end` (oldest → newest)."""
    out: list[date] = []
    d = end
    while len(out) < count:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    out.reverse()
    return out


@dataclass
class Panel:
    """Aligned point-in-time panel. `prices` and `returns` are (T × N) float64
    with NaN for missing cells; `returns[0]` is all-NaN (no prior close).
    `dates` (len T) and `tickers` (len N) index the rows/columns."""

    dates: list[date]
    tickers: list[str]
    prices: np.ndarray  # (T, N)
    returns: np.ndarray  # (T, N), row 0 = NaN
    dropped: list[str]  # requested tickers with no usable history (reported)

    @property
    def n_dates(self) -> int:
        return len(self.dates)

    @property
    def n_tickers(self) -> int:
        return len(self.tickers)

    def window_returns(self, t: int, lookback: int) -> np.ndarray:
        """The (lookback × N) returns slice ending AT row t inclusive — uses only
        data <= dates[t] (no look-ahead). Caller checks t-lookback+1 >= 1."""
        return self.returns[t - lookback + 1 : t + 1, :]

    def rebalance_indices(self, start: date, lookback: int) -> list[int]:
        """Row indices eligible to be rebalance days: dated >= `start` AND with a
        full `lookback` of real return rows behind them (row 0 is NaN, so t must
        be >= lookback)."""
        return [t for t in range(len(self.dates)) if self.dates[t] >= start and t >= lookback]


def build_panel(
    market_data,
    tickers: list[str],
    start,
    end,
    lookback_days: int,
    buffer_days: int = 15,
) -> Panel:
    """Fetch full histories ONCE and assemble the aligned panel spanning enough
    history before `start` to warm up a `lookback_days` window on the first
    rebalance date. `market_data` must expose get_closes_asof (wrap it with the
    on-disk cache for offline reuse). No fabrication: empty series are dropped and
    reported; short series are NaN-padded, never guessed."""
    start = start if isinstance(start, date) else date.fromisoformat(str(start))
    end = end if isinstance(end, date) else date.fromisoformat(str(end))

    n_span = len(business_days(start, end))
    fetch_len = n_span + lookback_days + buffer_days

    series: dict[str, list[float]] = {}
    dropped: list[str] = []
    for tk in tickers:
        closes = list(market_data.get_closes_asof(tk, end, fetch_len))
        if not closes:
            dropped.append(tk)
            continue
        series[tk] = [float(c) for c in closes]

    if not series:
        raise ValueError("no tickers returned any history — cannot build a panel")

    kept = [tk for tk in tickers if tk in series]
    max_len = min(fetch_len, max(len(v) for v in series.values()))
    dates = _bdays_ending(end, max_len)

    prices = np.full((max_len, len(kept)), np.nan, dtype=float)
    for j, tk in enumerate(kept):
        c = series[tk][-max_len:]  # trailing (right-aligned); ends at `end`
        prices[max_len - len(c) :, j] = c

    # CORRECTNESS (2026-07-03): a corrupt total-return adjusted_close is a data underflow, not
    # a tradeable price. Two forms, both treated as MISSING (NaN), consistent with "missing =
    # NaN, never fabricated": (i) non-positive (rounds to 0.0000 -> +inf return); (ii) a print
    # wildly off the name's OWN median -- e.g. KBL alternates ~0.001 vs a ~217 median, and
    # sizing at 0.001 would buy ~1e9 shares and blow up on the next mark. Guard bounds are
    # data-integrity (a print < 1% or > 100x a name's median is not a real equity price), NOT a
    # strategy knob; a no-op for split-only raw closes, so sections 1-12 are unchanged. This
    # sanitizes DATA, not signals (the strategy still uses rows <= t only), so it is not
    # look-ahead.
    prices[prices <= 0.0] = np.nan
    with np.errstate(invalid="ignore"):
        med = np.nanmedian(prices, axis=0)
    for j in range(prices.shape[1]):
        m = med[j]
        if np.isfinite(m) and m > 0.0:
            colbad = np.isfinite(prices[:, j]) & (
                (prices[:, j] < 0.01 * m) | (prices[:, j] > 100.0 * m)
            )
            prices[colbad, j] = np.nan

    # simple daily returns; NaN wherever either endpoint is missing (row 0 = NaN)
    returns = np.full_like(prices, np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        returns[1:, :] = prices[1:, :] / prices[:-1, :] - 1.0

    if dropped:
        log.warning("[statarb] %d ticker(s) had no history and were dropped", len(dropped))
    log.info(
        "[statarb] panel: %d dates × %d tickers (fetched <=%s, lookback %d)",
        max_len,
        len(kept),
        end.isoformat(),
        lookback_days,
    )
    return Panel(dates=dates, tickers=kept, prices=prices, returns=returns, dropped=dropped)
