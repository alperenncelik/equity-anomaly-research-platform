"""scripts/run_surprise_reduced.py -- EXPLORATORY reduced multi-metric earnings surprise (H3).

Off-ledger, event-driven. Tests the parts of a multi-metric earnings-surprise composite that are
implementable on EXISTING data (gross-profit surprise SUGP always; revenue surprise SURGE only
where a revenue consensus exists -- EODHD provides none), to decide whether buying analyst-
consensus data (FMP/Finnhub/IBES) for the full composite is justified. Reuses the peadbt/peadmc
event harness + the REALISTIC ADV cost model ("the EPS-PEAD killer"). NOT a registered trial; no
DSR / GO-NO-GO; qualfactor/ + ledger + params untouched.

PRE-DECLARED direction: LONG top-quintile composite / SHORT bottom-quintile (standard PEAD).
Reports gross AND net (post-ADV-cost) metrics, the daily-row A/B/2022 sub-period robustness, and
the correlation vs a plain EPS-surprise book (distinct from EPS-PEAD?). If the reduced signal
shows a cost-surviving edge -> buying consensus data for the full composite is justified; if it
dies on costs like EPS-PEAD -> more data will not rescue it.

PRICE SOURCE + MULTI-DAY RESUME. Event-window prices come from EODHD (NOT Polygon): Polygon's
plan returns HTTP 403 for historical timeframes ("Your plan doesn't include this data timeframe")
so it cannot price a 2015+ backtest. EODHD's 100k/day quota cannot cover the whole event-driven
run in one day, so prices are cached DURABLY on disk (surprise/pricecache -- one file per as-of
key, no TTL; historical prices never change, so cached entries survive across days) and the run
is RESUME-SAFE: a rerun serves cached prices and fetches only what is missing. A sustained EODHD
quota (402) triggers a clean QuotaExhausted stop with a progress report -- rerun the SAME command
after the quota resets (midnight GMT) until the study completes.

NETWORK main (EODHD). Reproduce (rerun daily until it completes):
    python scripts/run_surprise_reduced.py --json results/surprise_reduced_h3_2015plus.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from peadmc.costs import ADVCostModel  # noqa: E402
from peadmc.engine import PeadMcBacktester  # noqa: E402
from surprise.build import build_signed_events, coverage_diagnostic  # noqa: E402
from surprise.pricecache import QuotaExhausted  # noqa: E402
from surprise.robustness import _corr as _corr  # noqa: E402
from surprise.robustness import daily_returns_and_market, partition_daily  # noqa: E402

REPRODUCE = "python scripts/run_surprise_reduced.py --json results/surprise_reduced_h3_2015plus.json"
DEFAULT_JSON = "results/surprise_reduced_h3_2015plus.json"
HOLD_DAYS = 60
SURPRISE_THRESHOLD = 0.5  # SignedEvent.surprise is +1/-1/0 -> threshold 0.5 opens the quintile book
NOTIONAL_PCT = 0.02


def _n(x, p: int = 2) -> str:
    return "n/a" if x is None else f"{x:.{p}f}"


def _months_positive(dates: list, net: list) -> float | None:
    by_month: dict[str, float] = {}
    for d, r in zip(dates, net):
        if r == r:
            key = str(d)[:7]
            by_month[key] = (1.0 + by_month.get(key, 0.0)) * (1.0 + r) - 1.0 if key in by_month else r
    if not by_month:
        return None
    pos = sum(1 for v in by_month.values() if v > 0.0)
    return float(100.0 * pos / len(by_month))


def _strategy_metrics(res, dates, net, mkt) -> dict:
    s = res.summary
    beta = None
    from cashprof.engine import _aligned_beta

    beta = _aligned_beta(net, mkt)
    return {
        "net_sharpe": s.get("sharpe"),
        "gross_sharpe": (s.get("gross") or {}).get("sharpe"),
        "profit_factor": s.get("profit_factor"),
        "win_rate": s.get("win_rate"),
        "pct_positive_months": _months_positive(dates, net),
        "max_drawdown": s.get("max_drawdown"),
        "gross_max_drawdown": (s.get("gross") or {}).get("max_drawdown"),
        "aligned_abs_beta": abs(beta) if beta is not None else None,
        "n_round_trips": s.get("n_round_trips"),
        "n_opened": s.get("n_opened"),
        "avg_participation": s.get("avg_participation"),
        "pct_capped": s.get("pct_capped"),
        "total_costs": s.get("total_costs"),
    }


def _cost_sensitivity(res) -> dict:
    s = res.summary
    net_sh, gross_sh = s.get("sharpe"), (s.get("gross") or {}).get("sharpe")
    return {
        "gross_sharpe": gross_sh,
        "net_sharpe": net_sh,
        "sharpe_eaten_by_costs": (
            float(gross_sh - net_sh) if (gross_sh is not None and net_sh is not None) else None
        ),
        "total_costs": s.get("total_costs"),
        "avg_participation": s.get("avg_participation"),
        "pct_capped": s.get("pct_capped"),
        "note": "ADV slippage + participation cap (peadmc.costs) -- the EPS-PEAD killer.",
    }


def _conclude(comp: dict, sub: dict, corr_eps, cost: dict) -> str:
    net = comp["net_sharpe"]
    a, b = sub["sub_period_A"], sub["sub_period_B"]
    survives = net is not None and net > 0.0
    distinct = corr_eps is not None and abs(corr_eps) < 0.80
    ab = (
        a["net_sharpe"] is not None and a["net_sharpe"] > 0.0
        and b["net_sharpe"] is not None and b["net_sharpe"] > 0.0
    )
    corr_txt = "n/a" if corr_eps is None else f"{corr_eps:.2f}"
    return (
        f"Reduced multi-metric surprise (SUGP + SURGE-where-present) on 2015+: "
        f"gross Sharpe {_n(cost['gross_sharpe'])} -> NET Sharpe {_n(net)} after realistic ADV "
        f"costs ({'cost-surviving' if survives else 'NOT cost-surviving'}). "
        f"Distinctness vs plain EPS-PEAD: corr {corr_txt} "
        f"({'distinct' if distinct else 'not clearly distinct'}). "
        f"Sub-period A (<=2020) Sharpe {_n(a['net_sharpe'])} -> B (>=2021) Sharpe {_n(b['net_sharpe'])} "
        f"({'holds both halves' if ab else 'does not hold both halves'}). "
        f"If cost-surviving + distinct -> buying consensus data for the full composite is "
        f"justified; if it dies on costs like EPS-PEAD -> more data will not rescue it. "
        f"Exploratory descriptive summary only; not a registration or deployment verdict."
    )


def run_surprise_study(
    events,
    fund_panel,
    market_data,
    adv_of: dict,
    tier_of: dict,
    *,
    start: str,
    end: str,
    raw_rows_by_ticker: dict | None = None,
    revenue_of: dict | None = None,
    hold_days: int = HOLD_DAYS,
    notional_pct: float = NOTIONAL_PCT,
    git_commit=None,
    reproduce: str = REPRODUCE,
):
    """DI core (no network): build the composite + EPS books, run both through the SAME ADV-cost
    event engine, and assemble the JSON-safe payload + conclusion."""
    cost = ADVCostModel()
    coverage = coverage_diagnostic(raw_rows_by_ticker or {}, fund_panel)
    composite_events, eps_events, presence = build_signed_events(events, fund_panel, revenue_of)

    def _run(evs):
        return PeadMcBacktester(
            market_data, evs, cost, tier_of, adv_of,
            surprise_threshold=SURPRISE_THRESHOLD, hold_days=hold_days, notional_pct=notional_pct,
        ).run(start, end)

    res_comp = _run(composite_events)
    res_eps = _run(eps_events)
    dates, net, gross, mkt = daily_returns_and_market(res_comp, market_data)
    edates, eps_net, _, _ = daily_returns_and_market(res_eps, market_data)
    m = min(len(net), len(eps_net))
    corr_eps = _corr(net[:m], eps_net[:m])
    sub = partition_daily(dates, net, mkt)
    n_years = max(1e-9, (date.fromisoformat(end) - date.fromisoformat(start)).days / 365.25)
    ann_turnover = float(res_comp.summary.get("n_round_trips", 0) * 2 * notional_pct / n_years)

    comp_metrics = _strategy_metrics(res_comp, dates, net, mkt)
    comp_metrics["annualized_turnover"] = ann_turnover
    payload = {
        "exploratory": True,
        "registered": False,
        "study": "reduced multi-metric earnings surprise (SUGP + SURGE), event-driven, 2015+",
        "window": {"start": start, "end": end},
        "signal": {
            "SUGP": "(GP_q - E[GP_q]) / total_assets, E = seasonal-random-walk-with-drift (>=8 prior quarters), z-scored",
            "SURGE": "(revenue_actual - revenue_consensus) / total_assets, z-scored (ONLY where a consensus exists)",
            "composite": "weighted avg of AVAILABLE z-scored legs (0.5/0.5)",
            "pre_declared_direction": "LONG top-quintile composite / SHORT bottom-quintile (standard PEAD)",
            "cost_model": "peadmc.costs.ADVCostModel (ADV slippage + 10% participation cap) + short borrow",
        },
        "coverage_diagnostic": coverage,
        "signal_presence": presence,
        "strategies": {
            "composite": comp_metrics,
            "eps_pead": _strategy_metrics(res_eps, edates, eps_net, mkt[: len(eps_net)]),
        },
        "cost_sensitivity": _cost_sensitivity(res_comp),
        "sub_period_robustness": sub,
        "distinctness_vs_eps_pead": {
            "composite_vs_eps_daily_return_corr": corr_eps,
            "note": "Pearson on identical overlapping daily net-return rows.",
        },
        "reproduce": reproduce,
        "git_commit": git_commit,
    }
    conclusion = _conclude(comp_metrics, sub, corr_eps, payload["cost_sensitivity"])
    payload["conclusion"] = conclusion
    return payload, conclusion


# ── network wiring (main) ─────────────────────────────────────────────────────


def _git_commit():
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None if out.returncode == 0 else None
    except Exception:
        return None


ADV_CACHE_PATH = "data/surprise_adv_cache.json"


def _build_adv_map(md, events, adv_window: int, cache_path: str | None = None) -> dict:
    """{(ticker, report_date_iso): ADV$} = trailing-median dollar volume per event, with a
    CACHE-POISON GUARD: a 402/quota or connection error during a price fetch, or an empty-bars
    response, is NEVER cached -- the name is simply left uncached so a later run (after the
    quota resets) retries it, and the engine skips it this run (no ADV$ -> no position). Only
    GENUINE returned data is cached, and any pre-existing valid cache entry survives an errored
    run. The on-disk cache is written atomically (tmp + replace)."""
    import json
    import os
    import statistics

    cache: dict = {}
    if cache_path and os.path.exists(cache_path):
        try:
            with open(cache_path) as f:
                cache = json.load(f)
        except (OSError, ValueError):
            cache = {}

    adv_of: dict = {}
    dirty = False
    try:
        for e in events:
            rd = e.report_date.isoformat()
            key = (e.ticker, rd)
            ckey = f"{e.ticker}|{rd}"
            if ckey in cache:  # reuse a genuine cached ADV$
                adv_of[key] = cache[ckey]
                continue
            try:
                bars = md.get_bars_asof(e.ticker, e.report_date, adv_window + 3)
            except QuotaExhausted:
                raise  # sustained quota -> propagate to main() for a clean multi-day stop
            except Exception:  # a single quota/conn error -> leave UNCACHED; retry next run
                continue
            dv = [
                float(b["close"]) * float(b["volume"])
                for b in (bars or [])[-adv_window:]
                if b.get("close") and b.get("volume")
            ]
            if dv:  # genuine data -> use + cache
                v = float(statistics.median(dv))
                adv_of[key] = v
                cache[ckey] = v
                dirty = True
            # empty bars (no genuine data) -> do NOT cache; leave uncached
    finally:
        # Persist genuine entries even on a QuotaExhausted stop, so the multi-day resume keeps
        # the progress this run made.
        if cache_path and dirty:
            os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
            tmp = cache_path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(cache, f)
            os.replace(tmp, cache_path)
    return adv_of


def _print_resume_progress(exc, events, price_cache, adv_cache_path: str, md, fund_cache=None) -> None:
    """Clean multi-day stop report: how much is cached vs still missing, and how to resume.
    No traceback flood, no Ctrl+C -- durable caches are already persisted."""
    adv_cached = 0
    if os.path.exists(adv_cache_path):
        try:
            with open(adv_cache_path) as f:
                adv_cached = len(json.load(f))
        except (OSError, ValueError):
            adv_cached = 0
    price_files = price_cache.count_files() if hasattr(price_cache, "count_files") else "?"
    fund_files = fund_cache.count_files() if (fund_cache is not None and hasattr(fund_cache, "count_files")) else "?"
    n_fund_names = len({e.ticker for e in events})
    print("\n" + "=" * 72)
    print("EODHD QUOTA / OUTAGE REACHED -- clean stop for a multi-day resume (nothing crashed).")
    print(f"  {exc}")
    print(f"  events: {len(events)} total; ADV$ cached: {adv_cached}/{len(events)}")
    print(f"  fundamentals cached: {fund_files}/{n_fund_names} event names")
    print(f"  durable price-cache files: {price_files}; quota errors this run: {getattr(md, 'quota_errors', '?')}")
    print("  Historical as-of prices/fundamentals are cached durably (no TTL) and survive across days;")
    print("  outage-failed names were left UNCACHED (not poisoned) and will retry.")
    print("  RERUN THE SAME COMMAND after the EODHD quota resets (midnight GMT) -- it resumes from")
    print("  the cache and fetches only what is missing, until the study completes and writes the JSON.")


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv()
    from cashprof.params import UNIVERSE_SNAPSHOT_DIR, UNIVERSE_TIERS
    from config.settings import get_settings
    from connectors.eodhd_connector import EODHDClient
    from peadbt.events import build_events, fetch_earnings
    from peadmc.params import ADV_WINDOW_DAYS
    from pituniverse.membership import load_tiers
    from surprise.fundcache import (
        SURPRISE_FUND_CACHE_DIR,
        build_fundamentals_panel,
        build_guarded_fundamentals,
        purge_empty_entries,
    )
    from surprise.pricecache import build_durable_price_provider

    ap = argparse.ArgumentParser(description="Exploratory reduced multi-metric earnings surprise (2015+)")
    ap.add_argument("--snapshot-dir", default=UNIVERSE_SNAPSHOT_DIR)
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--end", default="2026-06-30")
    ap.add_argument("--json", default=DEFAULT_JSON)
    args = ap.parse_args()

    settings = get_settings()
    membership = load_tiers(args.snapshot_dir, UNIVERSE_TIERS)  # survivorship-free
    names = sorted(membership.all_names())
    client = EODHDClient()  # earnings (fundamentals use a dedicated guarded client)
    # Event-window PRICES from EODHD (Polygon's plan 403s on 2015+ history), wrapped with a DURABLE
    # poison-guarded cache + a QuotaGuard clean-stop layer for the multi-day resume.
    md, price_cache = build_durable_price_provider("total_return")

    # FUNDAMENTALS: purge any outage-poisoned empty cache entries so they refetch, then load via
    # the durable OUTAGE-GUARDED cache (a read/connect timeout is never cached as empty).
    purged = purge_empty_entries(SURPRISE_FUND_CACHE_DIR)
    if purged:
        print(f"[fundamentals] purged {purged} empty/poisoned cache entries -- they will refetch")
    fund_cache = build_guarded_fundamentals(SURPRISE_FUND_CACHE_DIR)

    raw_rows, _stats = fetch_earnings(client, names, args.start, args.end)
    events = build_events(raw_rows, settings.pead_max_abs_surprise, args.start, args.end)
    # PIT-gate events to the snapshot effective for the event date (peadmc driver pattern)
    events = [e for e in events if membership.is_member(e.ticker, e.report_date.isoformat())]
    revenue_of = {
        (str(r.get("ticker") or tk), str(r.get("report_date"))): (r.get("revenue_actual"), r.get("revenue_estimate"))
        for tk, rows in raw_rows.items()
        for r in rows or []
    }

    try:
        # Fundamentals for the EVENT tickers only (fewer calls; result identical), via the guard.
        fund_names = sorted({e.ticker for e in events})
        fund_panel = build_fundamentals_panel(
            fund_names, fund_cache, settings.fundamentals_reporting_lag_days
        )
        # ADV$ (trailing-21d median dollar volume) with the cache-poison guard, + tier.
        adv_of = _build_adv_map(md, events, ADV_WINDOW_DAYS, cache_path=ADV_CACHE_PATH)
        tier_of = {
            (e.ticker, e.report_date.isoformat()): 2  # conservative mid-tier; ADV impact is tier-independent
            for e in events
        }
        payload, conclusion = run_surprise_study(
            events, fund_panel, md, adv_of, tier_of,
            start=args.start, end=args.end, raw_rows_by_ticker=raw_rows, revenue_of=revenue_of,
            git_commit=_git_commit(),
        )
    except QuotaExhausted as e:
        _print_resume_progress(e, events, price_cache, ADV_CACHE_PATH, md, fund_cache)
        return 0  # clean stop -- rerun tomorrow to resume

    os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
    with open(args.json, "w") as f:
        json.dump(payload, f, indent=1)

    cov = payload["coverage_diagnostic"]
    c = payload["strategies"]["composite"]
    print("\n" + "=" * 72)
    print("REDUCED MULTI-METRIC EARNINGS SURPRISE (exploratory, off-ledger)")
    print(f"  coverage: revenue-consensus {cov['revenue_actual_and_consensus_frac']:.1%}, "
          f"GP-surprise computable {cov['gross_profit_surprise_computable_frac']:.1%}")
    print(f"  composite: gross Sharpe {c['gross_sharpe']!s} -> NET {c['net_sharpe']!s}, |beta| {c['aligned_abs_beta']!s}")
    print(f"\nCONCLUSION: {conclusion}\n\nWrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
