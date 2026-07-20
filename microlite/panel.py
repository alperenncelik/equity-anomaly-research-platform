"""microlite/panel.py -- daily OHLCV panel assembly + open/volume coverage preflight.

Assembles a date x ticker OHLCV panel from EODHD daily bars ({date, open, close, adjusted_close,
volume, adj_close}). Prices use the split-adjusted basis: adj_close is the active-mode adjusted
close and adj_open = open * (adj_close / close) applies the SAME split/adjustment factor to the
open, so overnight/intraday ratios are on one consistent basis. dollar_vol = close * volume (raw,
the standard Amihud/ADV dollar volume). Pure/network-free (bars are fetched by the caller through
the guarded cache); native floats, NaN for missing cells.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

# ── bad-data guard (applied at panel build; see _clean_prices) ──
# A sub-$1 price is a near-zero denominator that turns a tiny move into a spurious 100x+ daily
# return (and $0.001 -> $10 = 9999x), and is below the live order_min_price_usd anyway; drop it.
MIN_PRICE = 1.0
# A single-day price move beyond +/-100% vs the prior GOOD close is (for a tier-1/2 universe) a
# split-unadjusted / stale-then-jump artifact, not a real return; reject the day rather than
# compound it. Concentrated in the older (2015-2020) penny/delisted survivorship-free names.
MAX_ABS_DAILY_MOVE = 1.0


@dataclass
class OHLCVPanel:
    dates: list  # ISO date strings, ascending
    tickers: list  # column order (includes market_ticker)
    market_ticker: str
    adj_close: np.ndarray  # (T, N) split-adjusted close
    adj_open: np.ndarray  # (T, N) split-adjusted open
    dollar_vol: np.ndarray  # (T, N) raw close * volume
    overnight: np.ndarray  # (T, N) adj_open_t / adj_close_{t-1} - 1
    daily_ret: np.ndarray  # (T, N) adj_close_t / adj_close_{t-1} - 1
    bad_data_by_year: dict = field(default_factory=dict)  # {year: count} cells nulled by the guard


def _year(iso: str):
    try:
        return int(str(iso)[:4])
    except (TypeError, ValueError):
        return None


def fetch_all_bars(tickers, bars_cache) -> dict:
    """{ticker: [daily bars]} via the guarded durable cache. Propagates QuotaExhausted (from the
    cache) so the runner stops cleanly on a sustained outage/quota and resumes next run."""
    return {tk: bars_cache.fetch(tk) for tk in tickers}


def coverage_preflight(bars_by_ticker: dict, years=range(2015, 2027)) -> dict:
    """Per-year non-null coverage of `open` and `volume` -- the two fields the daily engine
    historically discarded -- over all bars in [min(years), max(years)]. JSON-safe."""
    present = {y: {"open": 0, "volume": 0, "n_bars": 0} for y in years}
    yset = set(years)
    for bars in bars_by_ticker.values():
        for b in bars or []:
            y = _year(b.get("date"))
            if y not in yset:
                continue
            present[y]["n_bars"] += 1
            if isinstance(b.get("open"), (int, float)) and not isinstance(b.get("open"), bool):
                present[y]["open"] += 1
            if isinstance(b.get("volume"), (int, float)) and not isinstance(b.get("volume"), bool):
                present[y]["volume"] += 1
    out = {}
    for y in years:
        n = present[y]["n_bars"]
        out[str(y)] = {
            "n_bars": n,
            "open_coverage": float(present[y]["open"] / n) if n else 0.0,
            "volume_coverage": float(present[y]["volume"] / n) if n else 0.0,
        }
    return out


def _adj_open(bar):
    o = bar.get("open")
    c = bar.get("close")
    ac = bar.get("adj_close")
    if not isinstance(o, (int, float)) or isinstance(o, bool):
        return np.nan
    if isinstance(c, (int, float)) and not isinstance(c, bool) and c > 0.0 and isinstance(ac, (int, float)):
        return float(o) * (float(ac) / float(c))  # apply the same split/adjust factor to open
    return float(o)


def _adj_close(bar):
    ac = bar.get("adj_close")
    if isinstance(ac, (int, float)) and not isinstance(ac, bool):
        return float(ac)
    c = bar.get("close")
    return float(c) if isinstance(c, (int, float)) and not isinstance(c, bool) else np.nan


def _dollar_vol(bar):
    c = bar.get("close")
    v = bar.get("volume")
    if all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (c, v)) and c > 0 and v >= 0:
        return float(c) * float(v)
    return np.nan


def _clean_prices(adj_close, adj_open, dollar_vol, dates, min_price, max_abs_move) -> dict:
    """Bad-data guard (mutates in place). Null (a) sub-`min_price` / non-positive prices -- near-
    zero denominators that explode daily returns -- and (b) any day whose adj_close moved more than
    `max_abs_move` vs the prior GOOD close (split-unadjusted / stale-then-jump artifacts). A rejected
    price does not become the reference for the next day, so a clean resume is compared to the last
    trusted close. A nulled cell is skipped everywhere downstream (signals, marking, ADV, sizing).
    Returns the rejection count by year."""
    n, m = adj_close.shape
    ratio_hi = 1.0 + float(max_abs_move)
    ratio_lo = 1.0 / ratio_hi
    bad: dict = {}
    for j in range(m):
        last = None
        for i in range(n):
            px = adj_close[i, j]
            if not np.isfinite(px):
                continue
            reject = px < min_price or px <= 0.0
            if not reject and last is not None:
                r = px / last
                reject = r > ratio_hi or r < ratio_lo
            if reject:
                adj_close[i, j] = np.nan
                adj_open[i, j] = np.nan
                dollar_vol[i, j] = np.nan
                y = _year(dates[i])
                if y is not None:
                    bad[y] = bad.get(y, 0) + 1
            else:
                last = px  # only a TRUSTED close advances the reference
    return {str(y): int(bad[y]) for y in sorted(bad)}


def build_ohlcv_panel(
    bars_by_ticker: dict,
    tickers: list,
    market_ticker: str = "SPY",
    *,
    min_price: float = MIN_PRICE,
    max_abs_daily_move: float = MAX_ABS_DAILY_MOVE,
) -> OHLCVPanel:
    """Assemble the panel over `tickers` (must include market_ticker). The date axis is the sorted
    union of all bar dates; a missing (ticker, date) cell is NaN. Prices pass through the bad-data
    guard (_clean_prices) BEFORE overnight/daily-return matrices are computed, so no near-zero /
    split-artifact price compounds. Overnight and daily-return matrices are precomputed (row 0 =
    NaN)."""
    by_ticker_date: dict = {}
    all_dates: set = set()
    for tk in tickers:
        d = {}
        for b in bars_by_ticker.get(tk) or []:
            iso = str(b.get("date"))[:10]
            if iso and iso != "None":
                d[iso] = b
                all_dates.add(iso)
        by_ticker_date[tk] = d
    dates = sorted(all_dates)
    n, m = len(dates), len(tickers)
    row_of = {d: i for i, d in enumerate(dates)}
    adj_close = np.full((n, m), np.nan)
    adj_open = np.full((n, m), np.nan)
    dollar_vol = np.full((n, m), np.nan)
    for j, tk in enumerate(tickers):
        for iso, b in by_ticker_date[tk].items():
            i = row_of[iso]
            adj_close[i, j] = _adj_close(b)
            adj_open[i, j] = _adj_open(b)
            dollar_vol[i, j] = _dollar_vol(b)
    bad_data_by_year = _clean_prices(adj_close, adj_open, dollar_vol, dates, min_price, max_abs_daily_move)
    overnight = np.full((n, m), np.nan)
    daily_ret = np.full((n, m), np.nan)
    if n >= 2:
        with np.errstate(divide="ignore", invalid="ignore"):
            prev = adj_close[:-1, :]
            overnight[1:, :] = np.where(prev > 0, adj_open[1:, :] / prev - 1.0, np.nan)
            daily_ret[1:, :] = np.where(prev > 0, adj_close[1:, :] / prev - 1.0, np.nan)
    return OHLCVPanel(
        dates=dates, tickers=list(tickers), market_ticker=market_ticker,
        adj_close=adj_close, adj_open=adj_open, dollar_vol=dollar_vol,
        overnight=overnight, daily_ret=daily_ret, bad_data_by_year=bad_data_by_year,
    )
