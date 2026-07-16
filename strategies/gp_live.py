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


def _cap_legs(
    weights: dict[str, float],
    gp_scores: dict[str, float],
    sectors: dict[str, str | None],
    k: int,
    shortable: dict[str, bool] | None = None,
) -> dict[str, float]:
    """SECTOR-BALANCED capacity cap: keep the strongest names per leg while holding the
    per-sector long/short counts EQUAL, so the capped $100k book stays market- AND
    sector-neutral (a plain global top-K by |GP| reintroduced sector bets, e.g.
    Industrials 1 long / 8 short). Each leg is then equal-weighted to exactly
    GROSS_TARGET/2 (gross 1.0, dollar-neutral). k <= 0 means no cap.

    Mechanism (only WHICH names the cap keeps changes; the GP formula / quintile ranking
    from qualfactor.target_weights are unchanged): within each sector, pair the i-th
    highest-GP long with the i-th lowest-GP short and rank pairs by long-minus-short GP
    spread; keep the top-k pairs across all sectors. Each kept pair adds one long AND one
    short to the SAME sector, so per-sector counts stay balanced by construction.

    The frozen PER_NAME_CAP (a concentration guard for the ~300-name backtest book) is
    NOT re-applied: the top-K cap IS the concentration control, and at K=25 the equal
    weight (0.5/25 = 0.02) equals that cap anyway.

    SHORTABILITY (live-only): when `shortable` is given, a bottom-quintile name the
    broker will not let us short (flag False, or absent/None -- fail-safe) is DROPPED
    from the short pool before pairing. Only the short side is filtered; the long leg
    and the GP ranking are untouched. Because the per-sector shorts are sorted by GP
    ascending, the pairing then keeps the next-lowest-GP SHORTABLE name in each sector,
    so the sector-balanced, dollar-neutral ~25/leg book is preserved (it backfills with
    a shortable name rather than tilting net-long). shortable=None => no filtering."""
    longs_by_sec: dict[str, list[str]] = {}
    shorts_by_sec: dict[str, list[str]] = {}
    for t, w in weights.items():
        sec = sectors.get(t) or "Unknown"
        if w > 0:
            longs_by_sec.setdefault(sec, []).append(t)
        elif shortable is None or shortable.get(t, False):
            shorts_by_sec.setdefault(sec, []).append(t)
        # else: non-shortable bottom-quintile name -> excluded from the short pool.
    for sec, names in longs_by_sec.items():
        names.sort(key=lambda t: (-gp_scores[t], t))  # strongest longs first
    for sec, names in shorts_by_sec.items():
        names.sort(key=lambda t: (gp_scores[t], t))  # strongest shorts first

    pairs: list[tuple[float, str, int, str, str]] = []
    for sec in set(longs_by_sec) & set(shorts_by_sec):
        m = min(len(longs_by_sec[sec]), len(shorts_by_sec[sec]))
        for i in range(m):
            lt, st = longs_by_sec[sec][i], shorts_by_sec[sec][i]
            spread = gp_scores[lt] - gp_scores[st]  # long-vs-short GP spread (signal strength)
            pairs.append((spread, sec, i, lt, st))
    pairs.sort(key=lambda p: (-p[0], p[1], p[2]))  # strongest spread first; deterministic
    if k and k > 0:
        pairs = pairs[:k]

    longs = [p[3] for p in pairs]
    shorts = [p[4] for p in pairs]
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


def _rank_and_weight(
    fundamentals: dict[str, dict | None],
    sectors: dict[str, str | None],
    names: list[str],
) -> tuple[dict[str, float], dict[str, float]]:
    """PURE: (gp_scores, quintile weights) over `names` using the FROZEN qualfactor
    definition + hygiene. Shared by run_gp_strategy and short_candidates so the ranking
    is defined once (both callers get byte-identical quintiles for the same inputs)."""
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
    return gp_scores, weights


def short_candidates(
    fundamentals: dict[str, dict | None],
    sectors: dict[str, str | None],
    universe: list[str],
) -> list[str]:
    """PURE: the bottom-quintile (short-eligible) names -- the ONLY names whose broker
    shortability matters for the live book. Query shortability for just these to avoid
    storming the broker with the full ~500-name universe. Sorted, deterministic."""
    _, weights = _rank_and_weight(fundamentals, sectors, universe)
    return sorted(t for t, w in weights.items() if w < 0)


def run_gp_strategy(
    fundamentals: dict[str, dict | None],
    sectors: dict[str, str | None],
    capital_usd: float,
    max_names_per_leg: int,
    universe: list[str] | None = None,
    shortable: dict[str, bool] | None = None,
) -> list[dict]:
    """PURE: build the GP target basket as PortfolioSignal dicts.

    fundamentals: {ticker: as_of fundamentals row (fundpanel/get_fundamentals_history
    shape) or None}. sectors: {ticker: GICS sector or None}. GP is computed with the
    frozen hygiene (cogs>0, assets>0); names failing it are dropped. Sector-neutral
    dollar-neutral quintiles (frozen qualfactor.portfolio.target_weights), then a
    SECTOR-BALANCED top-K/leg capacity cap.

    NOTE (faithfulness to the frozen backtest): the universe is NOT filtered by sector,
    so Financials and Real Estate names whose statements report cost_of_revenue>0 &
    total_assets>0 are INCLUDED even though gross profitability is not economically
    meaningful for them -- exactly as in the frozen qualfactor backtest (which excludes
    only by the cogs/assets hygiene, and drops the many COGS-null financials). The
    frozen def also has NO GP-magnitude cap, so a corrupt denominator can yield an
    implausible GP (e.g. a mis-reported total_assets); such names are left in to match
    the backtest rather than silently deviate from it.

    shortable (live-only): {ticker: broker will let us short it}. When given, bottom-
    quintile names flagged False (or absent/None -- fail-safe) are excluded from the
    SHORT leg and backfilled with the next-lowest-GP shortable name in the same sector
    (see _cap_legs), so the book stays dollar- & sector-neutral instead of tilting
    net-long when the broker rejects a hard-to-borrow name. None => no filtering (the
    ranking + long leg are identical either way).

    CONVENTION: size_usd and weight are POSITIVE magnitudes; `side` carries the
    direction (matching pead/pairs and risk.rule_engine._signed). Returns signals
    sorted by ticker.
    """
    names = universe if universe is not None else list(fundamentals.keys())
    gp_scores, weights = _rank_and_weight(fundamentals, sectors, names)

    if shortable is not None:
        excluded = [t for t, w in weights.items() if w < 0 and not shortable.get(t, False)]
        if excluded:
            log.info(
                "[gp_live] short leg: excluded %d non-shortable name(s): %s",
                len(excluded),
                ", ".join(sorted(excluded)),
            )
    weights = _cap_legs(weights, gp_scores, sectors, int(max_names_per_leg), shortable)

    def _figures(side: str, t: str) -> str:
        """Display-only /why rationale (code-rendered, never LLM). GP is a systematic
        factor, so the rationale is uniform per leg: long = top-quintile gross
        profitability, short = bottom-quintile. Carries the per-name GP value + sector
        so /why shows a meaningful line instead of empty 'no figures'."""
        gp = gp_scores.get(t)
        gp_str = f"{gp:.2f}" if isinstance(gp, (int, float)) and not isinstance(gp, bool) else "n/a"
        quintile = "top" if side == "long" else "bottom"
        return f"{quintile}-quintile gross profitability (GP {gp_str}, {sectors.get(t) or 'Unknown'})"

    signals: list[dict] = []
    for t in sorted(weights):
        w = float(weights[t])  # signed leg weight (long > 0, short < 0)
        side = "long" if w > 0 else "short"
        signals.append(
            {
                "ticker": t,
                "weight": round(abs(w), 6),  # POSITIVE magnitude; side carries direction
                "side": side,
                "strategy": "gp",
                "size_usd": round(abs(w) * float(capital_usd), 2),  # POSITIVE notional
                "figures": _figures(side, t),  # display-only /why rationale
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


def current_universe_sectors(path: str | None = None) -> dict[str, str]:
    """Committed per-ticker GICS sectors embedded in the live universe file (the
    authoritative, zero-fetch seed for the sector-neutral construction). Returns {} when
    the file has no `sectors` map (backward-compatible) or is unreadable."""
    p = path or get_settings().live_universe_path
    try:
        with open(p) as f:
            payload = json.load(f)
    except (OSError, ValueError):
        return {}
    secs = payload.get("sectors") if isinstance(payload, dict) else None
    return {str(t): str(s) for t, s in (secs or {}).items() if t and s}


def load_live_sectors(market_data, universe, cache_path, max_age_days, seed=None) -> dict:
    """{ticker: GICS sector or None} resolved committed-seed -> persistent disk cache ->
    live fetch (only for names STILL missing), then persisted.

    This replaces the old per-run ~1500 live sector lookups, which get rate-limited to
    empty and collapse the sector-neutral book to zero. Robust: a rate-limited/None live
    fetch falls back to the (even stale) cached value, so a fetch failure never DROPS a
    previously-known sector; nothing is fabricated. Logs how many names remain without a
    sector (dropped downstream by the frozen target_weights -- only those, never the
    whole book)."""
    seed = seed or {}
    prev: dict[str, str] = {}
    if os.path.exists(cache_path):
        try:
            with open(cache_path) as f:
                prev = json.load(f) or {}
        except (OSError, ValueError) as e:
            log.warning("[gp_live] sector cache unreadable (%s) -- refetching missing", e)
            prev = {}
    fresh = (
        os.path.exists(cache_path)
        and (time.time() - os.path.getmtime(cache_path)) < max_age_days * 86400
    )

    sectors: dict[str, str] = {}
    for t in universe:
        s = seed.get(t) or (prev.get(t) if fresh else None)
        if s:
            sectors[t] = s

    missing = [t for t in universe if not sectors.get(t)]
    n_fetched = 0
    for t in missing:
        s = None
        try:
            s = (market_data.get_fundamentals(t) or {}).get("sector")
        except Exception as e:  # rate-limit / bad name must not sink the basket
            log.debug("[gp_live] sector fetch failed for %s: %s", t, e)
            s = None
        if not s:
            s = prev.get(t)  # fall back to a previously-cached sector (never fabricate)
        if s:
            sectors[t] = s
            n_fetched += 1

    merged = {**prev, **{t: sectors[t] for t in universe if sectors.get(t)}}
    if merged != prev:
        try:
            os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
            with open(cache_path, "w") as f:
                json.dump(merged, f)
        except OSError as e:
            log.warning("[gp_live] could not write sector cache: %s", e)

    resolved = sum(1 for t in universe if sectors.get(t))
    dropped = len(universe) - resolved
    if dropped:
        log.warning(
            "[gp_live] %d/%d names have no sector -- dropped from the book (no fabrication)",
            dropped,
            len(universe),
        )
    log.info(
        "[gp_live] sectors resolved for %d/%d names (%d fetched live)",
        resolved,
        len(universe),
        n_fetched,
    )
    return {t: sectors.get(t) for t in universe}


def load_shortable_flags(
    broker, symbols, cache_path, max_age_days, require_easy_to_borrow
) -> dict[str, bool]:
    """{ticker: broker will let us short it} for the short-candidate `symbols`, using a
    persistent on-disk cache (short TTL). RAW per-asset flags ({shortable, easy_to_borrow})
    are cached so flipping require_easy_to_borrow needs no refetch. A FRESH cache is
    reused (only names missing from it are fetched); a STALE cache is fully refetched, so
    a name that has BECOME non-shortable is caught within the monthly cadence.

    Fail-safe: a symbol the broker omits (unknown/failed lookup) caches None and resolves
    to NOT shortable -- never a guessed 'yes'. Never raises into the caller."""
    raw: dict[str, dict | None] = {}
    fresh = (
        os.path.exists(cache_path)
        and (time.time() - os.path.getmtime(cache_path)) < max_age_days * 86400
    )
    if fresh:
        try:
            with open(cache_path) as f:
                raw = json.load(f) or {}
        except (OSError, ValueError) as e:
            log.warning("[gp_live] shortable cache unreadable (%s) -- refetching", e)
            raw = {}

    missing = [t for t in symbols if t not in raw]
    if missing:
        try:
            fetched = broker.get_asset_shortability(missing) or {}
        except Exception as e:  # a broker failure must not sink the basket
            log.warning(
                "[gp_live] shortability fetch failed (%s) -- names treated as not shortable", e
            )
            fetched = {}
        for t in missing:
            raw[t] = fetched.get(t)  # None when the broker could not resolve it (fail-safe)
        try:
            os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
            with open(cache_path, "w") as f:
                json.dump(raw, f)
        except OSError as e:
            log.warning("[gp_live] could not write shortable cache: %s", e)

    def _ok(flags) -> bool:
        if not isinstance(flags, dict):
            return False  # None / malformed -> not shortable
        if require_easy_to_borrow:
            return bool(flags.get("shortable")) and bool(flags.get("easy_to_borrow"))
        return bool(flags.get("shortable"))

    out = {t: _ok(raw.get(t)) for t in symbols}
    n_short = sum(1 for v in out.values() if v)
    log.info(
        "[gp_live] shortability: %d/%d short candidates are shortable (easy_to_borrow=%s)",
        n_short,
        len(symbols),
        require_easy_to_borrow,
    )
    return out


def build_gp_signals(
    market_data, capital_usd: float, today: str | None = None, settings=None, broker=None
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
        sectors = load_live_sectors(
            market_data,
            universe,
            s.gp_sectors_cache_path,
            s.gp_sectors_max_age_days,
            seed=current_universe_sectors(),
        )
        # SHORTABILITY: resolve broker shortable flags for ONLY the short-eligible
        # (bottom-quintile) names, so the live short leg holds names the broker will
        # actually let us short. The ranking + long leg are unchanged.
        from connectors.brokers import get_broker

        b = broker or get_broker()
        cands = short_candidates(fundamentals, sectors, universe)
        shortable = load_shortable_flags(
            b,
            cands,
            s.gp_shortable_cache_path,
            s.gp_shortable_max_age_days,
            s.gp_require_easy_to_borrow,
        )
        return run_gp_strategy(
            fundamentals,
            sectors,
            capital_usd,
            s.gp_max_names_per_leg,
            universe,
            shortable=shortable,
        )
    except Exception as e:  # a data failure must not crash the pipeline
        log.error("[gp_live] build_gp_signals failed (%s) -- no basket", e, exc_info=True)
        return []
