"""strategies/gp_live.py -- LIVE (paper) gross-profitability quality book.

A forward, out-of-sample SHADOW-TEST of the FROZEN qualfactor factor (family test
#12, docs/research/edge-research-log.md section 15). This is NOT a claim that GP is
validated; it does NOT bypass the risk engine or the human Telegram gate.

The factor DEFINITION is imported from qualfactor (never re-typed here):
  GP = (total_revenue - cost_of_revenue) / total_assets  (qualfactor.signal)
  sector-neutral dollar-neutral quintile long/short, gross 1.0  (qualfactor.portfolio)
Live differences from the backtest (disclosed):
  * fundamentals are CURRENT EODHD (survivorship/PIT is a backtest-only concern),
    fetched as_of today via fundpanel with the SAME committed hygiene (cogs>0,
    assets>0; COGS-null dropped);
  * the traded basket is capped to the top-K names by |GP| per leg so a $100k
    whole-share book is meaningfully sized (a disclosed capacity cap -- the
    formula / quintile / sector- & dollar-neutral construction are unchanged);
  * sizing uses the live account capital; the order layer applies the bad-data
    price floor + plausibility guards and diffs against current positions.

run_gp_strategy is PURE (inject fundamentals/sectors) and unit-tested network-free.
build_gp_signals is the live composition root (universe + cached fundamentals +
sectors). Native floats / JSON-safe. No fabrication: a name lacking usable
fundamentals is dropped, never invented.
"""

from __future__ import annotations

import json
import logging
import math
import os
import time
from datetime import date

from config.settings import get_settings
from qualfactor.params import GROSS_TARGET, MIN_SECTOR_NAMES, N_BUCKETS, PER_NAME_CAP
from qualfactor.portfolio import target_weights
from qualfactor.signal import gross_profitability

log = logging.getLogger(__name__)


def _cap_legs(weights: dict[str, float], gp_scores: dict[str, float], k: int) -> dict[str, float]:
    """Cap each leg to the top-`k` names by |GP| (longs = highest GP, shorts = lowest),
    then equal-weight each leg to exactly GROSS_TARGET/2 so the capped book is gross
    1.0 and dollar-neutral. k <= 0 means no cap. Deterministic (ticker tie-break).

    The frozen PER_NAME_CAP (a concentration guard for the ~300-name backtest book) is
    NOT re-applied here: the top-K cap IS the concentration control, and at the default
    K=25 the equal weight (0.5/25 = 0.02) equals that cap anyway. This keeps the live
    book at the intended gross 1.0 for any K rather than shrinking it."""
    longs = [t for t, w in weights.items() if w > 0]
    shorts = [t for t, w in weights.items() if w < 0]
    if k and k > 0:
        longs = sorted(longs, key=lambda t: (-gp_scores[t], t))[:k]
        shorts = sorted(shorts, key=lambda t: (gp_scores[t], t))[:k]
    out: dict[str, float] = {}
    if longs:
        wl = GROSS_TARGET / 2.0 / len(longs)
        for t in longs:
            out[t] = float(wl)
    if shorts:
        ws = GROSS_TARGET / 2.0 / len(shorts)
        for t in shorts:
            out[t] = float(-ws)
    return out


def run_gp_strategy(
    fundamentals: dict[str, dict | None],
    sectors: dict[str, str | None],
    capital_usd: float,
    max_names_per_leg: int,
    universe: list[str] | None = None,
) -> list[dict]:
    """PURE: build the GP target basket as PortfolioSignal dicts.

    fundamentals: {ticker: as_of fundamentals row (fundpanel/get_fundamentals_history
    shape) or None}. sectors: {ticker: GICS sector or None}. GP is computed with the
    frozen hygiene (cogs>0, assets>0); names failing it are dropped. Sector-neutral
    dollar-neutral quintiles (frozen qualfactor.portfolio.target_weights), then capped
    to top-K/leg. size_usd = weight * capital. Returns signals sorted by ticker.
    """
    names = universe if universe is not None else list(fundamentals.keys())
    gp_scores: dict[str, float] = {}
    for t in names:
        gp = gross_profitability(fundamentals.get(t))
        if gp is not None and math.isfinite(gp):
            gp_scores[t] = float(gp)

    weights = target_weights(
        gp_scores,
        sectors,
        N_BUCKETS,
        gross_target=GROSS_TARGET,
        per_name_cap=PER_NAME_CAP,
        min_sector_names=MIN_SECTOR_NAMES,
    )
    weights = _cap_legs(weights, gp_scores, int(max_names_per_leg))

    signals: list[dict] = []
    for t in sorted(weights):
        w = float(weights[t])
        signals.append(
            {
                "ticker": t,
                "weight": round(w, 6),
                "side": "long" if w > 0 else "short",
                "strategy": "gp",
                "size_usd": round(w * float(capital_usd), 2),
            }
        )
    log.info(
        "[gp_live] %d GP signals (%d long / %d short) over %d ranked names",
        len(signals),
        sum(1 for s in signals if s["side"] == "long"),
        sum(1 for s in signals if s["side"] == "short"),
        len(gp_scores),
    )
    return signals


# ── live composition root (network + on-disk monthly cache) ───────────────────


def current_universe(path: str | None = None) -> list[str]:
    """Current investable universe for the LIVE GP book, from the COMMITTED flat file
    (config.live_universe_path, default universe/live_tier1_2.json).

    RUNTIME-SAFE: no data/ or pituniverse dependency -- data/ is excluded from the
    image and shadowed by the /app/data volume, so the live container cannot read the
    snapshots. Regenerate the file offline with scripts/refresh_live_universe.py. A
    name that has since delisted is dropped later when its price/fundamentals are
    unavailable. Returns [] (logged) if the file is missing/unreadable -- the caller
    then produces no basket rather than fabricate one."""
    p = path or get_settings().live_universe_path
    try:
        with open(p) as f:
            payload = json.load(f)
    except (OSError, ValueError) as e:
        log.error("[gp_live] live universe file %s unreadable (%s) -- empty universe", p, e)
        return []
    tickers = payload.get("tickers") if isinstance(payload, dict) else payload
    return sorted({str(t) for t in (tickers or []) if t})


def load_live_fundamentals(client, universe, cache_path, max_age_days, today, lag_days) -> dict:
    """{ticker: as_of fundamentals row (or None)} for `today`, using a monthly on-disk
    cache. A fresh cache (younger than max_age_days) is reused; otherwise missing
    names are fetched via get_fundamentals_history (sequential -- respects EODHD rate
    limits) and cached. A per-name fetch failure caches [] (reported, never
    fabricated). Returns fundpanel.as_of(today) per name."""
    from fundpanel.panel import FundamentalsPanel

    rows_by_ticker: dict[str, list] = {}
    fresh = (
        os.path.exists(cache_path)
        and (time.time() - os.path.getmtime(cache_path)) < max_age_days * 86400
    )
    if fresh:
        try:
            with open(cache_path) as f:
                rows_by_ticker = json.load(f)
        except (OSError, ValueError) as e:
            log.warning("[gp_live] fundamentals cache unreadable (%s) -- refetching", e)
            rows_by_ticker = {}
    missing = [t for t in universe if t not in rows_by_ticker]
    for i, t in enumerate(missing):
        try:
            rows_by_ticker[t] = client.get_fundamentals_history(t)
        except Exception as e:  # a bad name must not sink the basket
            log.warning("[gp_live] fundamentals fetch failed for %s: %s", t, e)
            rows_by_ticker[t] = []
        if (i + 1) % 200 == 0:
            log.info("[gp_live] fundamentals: fetched %d/%d missing", i + 1, len(missing))
    if missing or not fresh:
        try:
            os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
            with open(cache_path, "w") as f:
                json.dump(rows_by_ticker, f)
        except OSError as e:
            log.warning("[gp_live] could not write fundamentals cache: %s", e)

    panel = FundamentalsPanel(rows_by_ticker, lag_days=lag_days)
    return {t: panel.as_of(t, today) for t in universe}


def _load_sectors(market_data, universe) -> dict:
    """{ticker: GICS sector or None} via the injected market-data service (its own
    fundamentals cache backs this). Missing -> None (excluded downstream)."""
    out: dict[str, str | None] = {}
    for t in universe:
        try:
            out[t] = (market_data.get_fundamentals(t) or {}).get("sector")
        except Exception:
            out[t] = None
    return out


def build_gp_signals(
    market_data, capital_usd: float, today: str | None = None, settings=None
) -> list[dict]:
    """LIVE composition: current universe + cached current fundamentals + sectors ->
    run_gp_strategy. Network-heavy (monthly job). Never raises into the caller: on any
    failure it logs and returns [] (no basket), never a fabricated one."""
    s = settings or get_settings()
    today = today or date.today().isoformat()
    try:
        from connectors.eodhd_connector import EODHDClient

        universe = current_universe()
        fundamentals = load_live_fundamentals(
            EODHDClient(),
            universe,
            s.gp_fundamentals_cache_path,
            s.gp_fundamentals_max_age_days,
            today,
            s.fundamentals_reporting_lag_days,
        )
        sectors = _load_sectors(market_data, universe)
        return run_gp_strategy(fundamentals, sectors, capital_usd, s.gp_max_names_per_leg, universe)
    except Exception as e:  # a data failure must not crash the pipeline
        log.error("[gp_live] build_gp_signals failed (%s) -- no basket", e, exc_info=True)
        return []
