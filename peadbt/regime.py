"""peadbt/regime.py — OFFLINE regime-robustness diagnostic for the market-neutral
short-side PEAD book (docs/research/edge-research-log.md §4/§5). Open question: does the
hedged alpha HOLD OUTSIDE the bull, or was it merely revealed by hedging within a
bull regime? 2022 has a real bear leg (S&P ~−19%, Nasdaq ~−33%), so it is testable
IN-SAMPLE — no new data.

IMPORTANT scope note: the §4 walk-forward OOS begins 2022-12-21 (train 252 → all of
the Jan–Oct 2022 bear sits in the initial IS window and can NEVER be an OOS day). So
this diagnostic conditions the FULL-PERIOD IN-SAMPLE book (short-only + SPY hedge,
hold 40, threshold 0 — both pre-declared, nothing fitted, so full-sample ≠ overfit;
it is exactly what the deployable strategy trades each day). The §4 WF GO verdict is
untouched.

Pure bucketing (bucket_report / partition / calendar_labels) is network-free and
unit-tested; spy_regime_labels takes a point-in-time SPY as-of function (no
look-ahead). NO fabrication: no VIX feed exists → the vol regime uses a labelled
REALIZED-vol proxy; a date lacking enough SPY history gets an 'unknown' label and is
reported, never guessed. Native floats / JSON-safe.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from typing import Callable, Optional

from analytics import metrics as M
from peadbt.walkforward import evaluate_verdict

# Pre-declared regime knobs (fixed before seeing results; do not tune).
MA_WINDOW = 200  # SPY trend: close vs 200-day moving average
VOL_WINDOW = 21  # realized-vol proxy: trailing 21-trading-day annualized vol
DD_WINDOW = 252  # drawdown reference: trailing 252-day peak
DD_THRESHOLD = 0.10  # SPY > 10% off its trailing-252 peak = "in drawdown"
SPY_LOOKBACK = 260  # trailing SPY closes to request per date (covers all of the above)
CALENDAR_CUTOFF = "2023"  # dates with year < 2023 → the 2022 (bear) bucket


# ── pure return-bucket metrics ────────────────────────────────────────────────


def _returns_profit_factor(returns) -> Optional[float]:
    ups = sum(r for r in returns if r > 0)
    downs = sum(-r for r in returns if r < 0)
    return float(ups / downs) if downs > 0 else None


def _max_drawdown_from_returns(returns) -> Optional[float]:
    eq = [1.0]
    for r in returns:
        eq.append(eq[-1] * (1.0 + float(r)))
    return M.max_drawdown(eq)


def pct_positive_months(returns, dates) -> tuple[Optional[float], int]:
    """% of positive calendar months within the bucket (bucket days grouped by month,
    compounded). Coarser than %positive-fold-windows but the closest per-bucket analog."""
    by_month: dict[str, list[float]] = defaultdict(list)
    for r, d in zip(returns, dates):
        by_month[str(d)[:7]].append(float(r))
    mrets = []
    for v in by_month.values():
        m = 1.0
        for x in v:
            m *= 1.0 + x
        mrets.append(m - 1.0)
    if not mrets:
        return None, 0
    return float(sum(1 for x in mrets if x > 0) / len(mrets)), len(mrets)


def bucket_report(returns, dates, max_dd: float = 0.25) -> dict:
    """Per-regime-bucket metrics on the hedged daily returns + a SANITY-CHECK verdict
    against the same pre-registered bars (small samples → do NOT over-read)."""
    r = [float(x) for x in returns]
    n = len(r)
    if n == 0:
        return {
            "n_days": 0,
            "mean_daily": None,
            "net_sharpe": None,
            "profit_factor": None,
            "max_drawdown": None,
            "pct_positive_months": None,
            "n_months": 0,
            "verdict": None,
        }
    pm, nm = pct_positive_months(r, dates)
    summary = {
        "n_days": n,
        "mean_daily": float(statistics.fmean(r)),
        "ann_return": float(statistics.fmean(r) * M.TRADING_DAYS),
        "net_sharpe": M.sharpe(r),
        "profit_factor": _returns_profit_factor(r),
        "max_drawdown": _max_drawdown_from_returns(r),
        "pct_positive_months": pm,
        "n_months": nm,
    }
    verdict_stats = {
        "net_sharpe": summary["net_sharpe"],
        "profit_factor": summary["profit_factor"],
        "pct_positive_windows": (pm * 100.0) if pm is not None else None,
        "max_drawdown": summary["max_drawdown"],
    }
    summary["verdict"] = evaluate_verdict(verdict_stats, max_dd)
    return summary


def partition(returns, dates, label_map: dict) -> dict:
    """Split (returns, dates) into {label: (returns, dates)} by a per-date label."""
    out: dict[str, tuple[list, list]] = {}
    for r, d in zip(returns, dates):
        lab = label_map.get(d)
        if lab is None:
            lab = "unknown"
        out.setdefault(lab, ([], []))
        out[lab][0].append(r)
        out[lab][1].append(d)
    return out


def regime_report(returns, dates, label_map: dict, max_dd: float = 0.25) -> dict:
    parts = partition(returns, dates, label_map)
    return {lab: bucket_report(r, d, max_dd) for lab, (r, d) in sorted(parts.items())}


# ── labelers ──────────────────────────────────────────────────────────────────


def calendar_labels(dates, cutoff: str = CALENDAR_CUTOFF) -> dict:
    """< cutoff year → 'bear_2022'; else 'bull_2023on'."""
    return {d: ("bear_2022" if str(d)[:4] < cutoff else "bull_2023on") for d in dates}


def _spy_features(closes) -> dict:
    """Point-in-time SPY features from a trailing close series (oldest→newest, all
    ≤ the as-of date). Returns None fields when history is insufficient — never
    fabricated."""
    c = [float(x) for x in closes]
    if len(c) < 2:
        return {"close": None, "ma": None, "vol": None, "dd": None}
    close = c[-1]
    ma = statistics.fmean(c[-MA_WINDOW:]) if len(c) >= MA_WINDOW else None
    vol = None
    if len(c) >= VOL_WINDOW + 1:
        win = c[-(VOL_WINDOW + 1) :]
        rets = [win[i] / win[i - 1] - 1.0 for i in range(1, len(win)) if win[i - 1] > 0]
        if len(rets) > 1:
            vol = statistics.pstdev(rets) * (M.TRADING_DAYS**0.5)
    peak_win = c[-DD_WINDOW:] if len(c) >= DD_WINDOW else c
    dd = close / max(peak_win) - 1.0 if peak_win and max(peak_win) > 0 else None
    return {"close": close, "ma": ma, "vol": vol, "dd": dd}


def spy_regime_labels(
    dates,
    spy_asof_fn: Callable[[str, int], list],
    lookback: int = SPY_LOOKBACK,
    dd_threshold: float = DD_THRESHOLD,
) -> dict:
    """Compute SPY-trend / realized-vol / drawdown labels per date from a point-in-time
    SPY as-of function `spy_asof_fn(date_iso, lookback) -> trailing closes ≤ date`.
    Vol is split at the SAMPLE MEDIAN (pre-declared rule). Returns the three label maps
    plus the parameters used (vol_median, dd_threshold) for disclosure."""
    feats = {d: _spy_features(spy_asof_fn(d, lookback)) for d in dates}
    vols = [f["vol"] for f in feats.values() if f["vol"] is not None]
    vol_median = statistics.median(vols) if vols else None

    trend: dict[str, Optional[str]] = {}
    vol_lab: dict[str, Optional[str]] = {}
    dd_lab: dict[str, Optional[str]] = {}
    for d, f in feats.items():
        trend[d] = (
            None
            if f["ma"] is None or f["close"] is None
            else ("spy_above_200ma" if f["close"] >= f["ma"] else "spy_below_200ma")
        )
        vol_lab[d] = (
            None
            if f["vol"] is None or vol_median is None
            else ("high_vol" if f["vol"] >= vol_median else "low_vol")
        )
        dd_lab[d] = (
            None
            if f["dd"] is None
            else ("spy_drawdown" if f["dd"] <= -dd_threshold else "spy_normal")
        )
    return {
        "trend": trend,
        "vol": vol_lab,
        "drawdown": dd_lab,
        "vol_median": vol_median,
        "dd_threshold": dd_threshold,
    }
