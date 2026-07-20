"""execwindow/profile.py -- assemble the per-bucket execution-window profile from minute bars.

Pure / DI (network-free): given {symbol: [raw Polygon minute bars]}, group by (ET trading day,
session bucket) and compute per-bucket trades-only spread proxies + volume share + realized vol,
per name and aggregated across names. A symbol with no minute data is reported unavailable, never
fabricated. Native floats / None throughout.
"""

from __future__ import annotations

import numpy as np

from execwindow.buckets import (
    BUCKET_LABELS,
    CLOSE_BUCKET,
    OPEN_BUCKET,
    bucket_of,
    et_date,
)
from execwindow.estimators import (
    corwin_schultz_bps,
    hl_range_bps,
    realized_vol_bps,
    roll_spread_bps,
)

SPREAD_PROXY_KEYS = ("corwin_schultz_bps", "roll_spread_bps", "hl_range_bps")
PROXIES_NOTE = (
    "corwin_schultz_bps / roll_spread_bps / hl_range_bps are TRADES-ONLY spread ESTIMATORS "
    "(no NBBO on this plan): proxies reliable for COMPARING times of day, NOT for exact spread levels."
)


def parse_minute_bars(results: list) -> list:
    """Normalize raw Polygon aggs rows -> [{t, o, h, l, c, v}] (native floats), dropping rows without
    a timestamp or a positive close. `results` is the concatenated (paginated) aggs `results` list."""
    out = []
    for r in results or []:
        t = r.get("t")
        c = r.get("c")
        if t is None or not isinstance(c, (int, float)) or c <= 0:
            continue
        out.append({
            "t": int(t),
            "o": _f(r.get("o")), "h": _f(r.get("h")), "l": _f(r.get("l")),
            "c": _f(r.get("c")), "v": _f(r.get("v")) or 0.0,
        })
    return out


def _per_name_profile(bars: list) -> dict | None:
    """Per-(day, bucket) metrics averaged across days -> {bucket: {metrics}}. None if no session bars."""
    # group bars by (et_date, bucket)
    by_day_bucket: dict = {}
    day_volume: dict = {}
    for b in bars:
        bk = bucket_of(b["t"])
        if bk is None:
            continue
        d = et_date(b["t"])
        by_day_bucket.setdefault((d, bk), []).append(b)
        day_volume[d] = day_volume.get(d, 0.0) + (b["v"] or 0.0)
    if not by_day_bucket:
        return None
    # accumulate per bucket across days
    acc = {label: {"cs": [], "roll": [], "hl": [], "volshare": [], "rvol": [], "minutes": 0, "days": set()} for label in BUCKET_LABELS}
    for (d, bk), rows in by_day_bucket.items():
        rows.sort(key=lambda x: x["t"])
        highs = [r["h"] for r in rows]
        lows = [r["l"] for r in rows]
        closes = [r["c"] for r in rows]
        vol = sum(r["v"] or 0.0 for r in rows)
        a = acc[bk]
        _append(a["cs"], corwin_schultz_bps(highs, lows))
        _append(a["roll"], roll_spread_bps(closes))
        _append(a["hl"], hl_range_bps(highs, lows, closes))
        _append(a["rvol"], realized_vol_bps(closes))
        dv = day_volume.get(d, 0.0)
        if dv > 0:
            a["volshare"].append(vol / dv)
        a["minutes"] += len(rows)
        a["days"].add(d)
    out = {}
    for label in BUCKET_LABELS:
        a = acc[label]
        out[label] = {
            "corwin_schultz_bps": _mean(a["cs"]),
            "roll_spread_bps": _mean(a["roll"]),
            "hl_range_bps": _mean(a["hl"]),
            "volume_share": _mean(a["volshare"]),
            "realized_vol_bps": _mean(a["rvol"]),
            "n_days": len(a["days"]),
            "n_minutes": int(a["minutes"]),
        }
    return out


def build_execution_window_profile(
    minute_bars_by_symbol: dict,
    *,
    window: dict | None = None,
    source: str = "",
    reproduce: str = "",
    git_commit=None,
) -> dict:
    """DI core: per-name profiles + a cross-name aggregate per bucket + a plain conclusion."""
    per_name: dict = {}
    unavailable: list = []
    for sym, bars in minute_bars_by_symbol.items():
        prof = _per_name_profile(bars) if bars else None
        if prof is None:
            unavailable.append(sym)
            per_name[sym] = None
        else:
            per_name[sym] = prof

    # aggregate across names with data: mean + median per bucket per metric
    aggregate = {}
    metric_keys = ("corwin_schultz_bps", "roll_spread_bps", "hl_range_bps", "volume_share", "realized_vol_bps")
    for label in BUCKET_LABELS:
        agg = {"n_names": 0}
        for mk in metric_keys:
            vals = [per_name[s][label][mk] for s in per_name if per_name[s] and per_name[s][label][mk] is not None]
            agg[f"{mk}_mean"] = _mean(vals)
            agg[f"{mk}_median"] = _median(vals)
        agg["n_names"] = sum(1 for s in per_name if per_name[s] and per_name[s][label]["n_minutes"] > 0)
        aggregate[label] = agg

    conclusion = _conclude(aggregate, len(per_name) - len(unavailable), len(unavailable))
    return {
        "exploratory": True,
        "registered": False,
        "study": "intraday execution-window profile: trades-only spread proxies + volume/vol by ET time-of-day bucket, from minute bars",
        "window": window or {},
        "source": source,
        "buckets": BUCKET_LABELS,
        "proxies_note": PROXIES_NOTE,
        "n_symbols": len(per_name),
        "n_symbols_with_data": len(per_name) - len(unavailable),
        "symbols_unavailable": sorted(unavailable),
        "aggregate_by_bucket": aggregate,
        "per_name": per_name,
        "reproduce": reproduce,
        "git_commit": git_commit,
        "conclusion": conclusion,
    }


def _composite_spread(agg_bucket: dict):
    """Mean of the available spread-proxy means (CS / Roll / HL) for a bucket -- a single comparable
    'cheapness' number. None if no proxy is available."""
    vals = [agg_bucket[f"{k}_mean"] for k in SPREAD_PROXY_KEYS if agg_bucket.get(f"{k}_mean") is not None]
    return _mean(vals)


def _conclude(aggregate: dict, n_with, n_unavail) -> str:
    comp = {label: _composite_spread(aggregate[label]) for label in BUCKET_LABELS}
    avail = {k: v for k, v in comp.items() if v is not None}
    if not avail:
        return (
            "Intraday execution-window profile (exploratory, off-ledger): no bucket had a usable "
            "spread proxy, so the cheapest window cannot be identified from this data. " + PROXIES_NOTE
        )
    cheapest = min(avail, key=avail.get)
    open_c = comp.get(OPEN_BUCKET)
    close_c = comp.get(CLOSE_BUCKET)
    parts = [
        f"Intraday execution-window profile from {n_with} names ({n_unavail} unavailable), exploratory "
        f"and off-ledger. Composite trades-only spread proxy (mean of Corwin-Schultz / Roll / high-low "
        f"range, bps) by bucket: " + ", ".join(f"{lab} {('n/a' if comp[lab] is None else f'{comp[lab]:.0f}')}" for lab in BUCKET_LABELS) + "."
    ]
    parts.append(f"(i) CHEAPEST bucket on the spread proxies is {cheapest} ({avail[cheapest]:.0f} bps composite).")
    if open_c is not None and avail.get(cheapest) is not None:
        saving = open_c - avail[cheapest]
        parts.append(
            f"(ii) our current execution is the {OPEN_BUCKET} open ({open_c:.0f} bps); moving to {cheapest} "
            f"is an estimated {saving:.0f} bps one-way saving on the proxy ({'cheaper' if saving > 0 else 'no cheaper'})."
        )
    else:
        parts.append(f"(ii) the {OPEN_BUCKET} open proxy is unavailable, so the open-vs-cheapest saving cannot be quantified.")
    if close_c is not None:
        rel = "" if open_c is None else f" ({open_c - close_c:+.0f} bps vs the open)"
        parts.append(f"(iii) the closing bucket {CLOSE_BUCKET} is {close_c:.0f} bps composite{rel} -- relevant since a monthly rebalance has no urgency and can use the close.")
    else:
        parts.append(f"(iii) the closing bucket {CLOSE_BUCKET} proxy is unavailable.")
    parts.append("Descriptive comparison only; not a registration, GO/NO-GO, or deployment verdict. " + PROXIES_NOTE)
    return " ".join(parts)


def _f(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None


def _append(lst, v):
    if v is not None and np.isfinite(v):
        lst.append(float(v))


def _mean(vals):
    vals = [v for v in vals if v is not None and np.isfinite(v)]
    return float(np.mean(vals)) if vals else None


def _median(vals):
    vals = [v for v in vals if v is not None and np.isfinite(v)]
    return float(np.median(vals)) if vals else None
