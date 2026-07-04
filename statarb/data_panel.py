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
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np

from backtest.engine import business_days
from statarb.panel_validation import validate_columns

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
    excluded_invalid: list[dict] = field(default_factory=list)  # names failing panel validation
    extreme_but_consistent: list[dict] = field(
        default_factory=list
    )  # off-median but raw-corroborated (kept)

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

    # DATA-INTEGRITY VALIDATION (statarb/panel_validation.py): a name whose price series fails a
    # physical-bounds check (non-positive, beyond-split jump, or an off-median extreme that the
    # RAW close does NOT corroborate) is EXCLUDED and REPORTED, never silently repaired. Two-pass:
    # pass 1 flags off-median CANDIDATES; we then fetch their RAW close (get_bars_asof `close`) so
    # pass 2 can apply the cross-consistency rule (a raw-consistent extreme is KEPT as
    # extreme_but_consistent, e.g. AMC; a corrupt adjustment is excluded, e.g. ACOR). No-op for
    # clean split-only closes (sections 1-12 unchanged); it inspects DATA, not signals.
    _, cand_excl, _ = validate_columns(prices, kept)
    offmed = [e["ticker"] for e in cand_excl if e["reason"].startswith("off-median")]
    raw_prices = None
    if offmed and hasattr(market_data, "get_bars_asof"):
        raw_prices = np.full((max_len, len(kept)), np.nan, dtype=float)
        col_of = {tk: i for i, tk in enumerate(kept)}
        for tk in offmed:
            try:
                bars = market_data.get_bars_asof(tk, end, fetch_len)
            except Exception:
                bars = []
            c = [b.get("close") for b in bars][-max_len:]
            if c:
                arr = np.array(
                    [x if isinstance(x, (int, float)) else np.nan for x in c], dtype=float
                )
                raw_prices[max_len - len(arr) :, col_of[tk]] = arr
    keep_idx, excluded_invalid, extreme_but_consistent = validate_columns(prices, kept, raw_prices)
    if excluded_invalid or extreme_but_consistent:
        log.warning(
            "[statarb] validation: %d EXCLUDED (%s), %d extreme_but_consistent",
            len(excluded_invalid),
            ", ".join(v["ticker"] for v in excluded_invalid[:12]),
            len(extreme_but_consistent),
        )
    kept = [kept[i] for i in keep_idx]
    prices = prices[:, keep_idx]

    # simple daily returns; NaN wherever either endpoint is missing (row 0 = NaN)
    returns = np.full_like(prices, np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        returns[1:, :] = prices[1:, :] / prices[:-1, :] - 1.0

    if dropped:
        log.warning("[statarb] %d ticker(s) had no history and were dropped", len(dropped))
    log.info(
        "[statarb] panel: %d dates × %d tickers (fetched <=%s, lookback %d, %d excluded-invalid)",
        max_len,
        len(kept),
        end.isoformat(),
        lookback_days,
        len(excluded_invalid),
    )
    return Panel(
        dates=dates,
        tickers=kept,
        prices=prices,
        returns=returns,
        dropped=dropped,
        excluded_invalid=excluded_invalid,
        extreme_but_consistent=extreme_but_consistent,
    )
