"""
test_risk_management.py — unit tests for portfolio/risk improvements.

No network. Covers each new control plus the centralized config:
  1. Net exposure limit
  2. Sector exposure limit (net; hedged pair = ~0 sector risk)
  3. Pair exposure limits (per-pair gross + total pairs gross)
  4. Maximum drawdown protection (pre-trade estimate)
  5. Maximum portfolio risk (VaR)
  6. Correlation check (opt-in; flags highly correlated distinct positions)
  7. A clean market-neutral book passes everything
  8. Position-sizing helpers (equal / confidence weighting honor the cap)

Run:  python test_risk_management.py   (exit 0 = all pass)
"""

import sys
import zlib
from dataclasses import replace

import numpy as np

from risk.config import get_risk_limits
from risk.rule_engine import (
    _drawdown_proxy,
    _var_fixed,
    check_correlation,
    compute_max_drawdown,
    compute_portfolio_var,
    evaluate_risk,
)
from risk.sizing import confidence_weights, equal_weight, notional

results: list[tuple[str, bool]] = []
LIMITS = get_risk_limits()
RISK_ON = {
    "regime": "risk_on",
    "vix": 15.0,
    "yield_curve_spread": 0.4,
    "growth": 0.3,
    "confidence": 0.8,
}
CAP = 100_000.0


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def has(violations, needle):
    return any(needle.lower() in v.lower() for v in violations)


def pead(ticker, side, size, conf=0.5):
    return {
        "ticker": ticker,
        "weight": size / CAP,
        "side": side,
        "strategy": "pead",
        "size_usd": size,
    }


def pair_legs(a, b, side_a, side_b, size, pair_id):
    return [
        {
            "ticker": a,
            "weight": size / CAP,
            "side": side_a,
            "strategy": "pairs",
            "size_usd": size,
            "pair_id": pair_id,
            "leg": "a",
            "hedge_ratio": 1.0,
        },
        {
            "ticker": b,
            "weight": size / CAP,
            "side": side_b,
            "strategy": "pairs",
            "size_usd": size,
            "pair_id": pair_id,
            "leg": "b",
            "hedge_ratio": 1.0,
        },
    ]


# ── 1. Net exposure ───────────────────────────────────────────────────────────
def test_net_exposure():
    # Three all-long PEAD names at 10% each = 30% gross AND 30% net.
    book = [pead("AAPL", "long", 10_000), pead("MSFT", "long", 10_000), pead("KO", "long", 10_000)]
    tight = replace(LIMITS, net_exposure_limit=0.20)  # 30% > 20% → breach
    r = evaluate_risk(book, CAP, RISK_ON, limits=tight)
    loose = evaluate_risk(book, CAP, RISK_ON, limits=replace(LIMITS, net_exposure_limit=1.0))
    check(
        "net_exposure_limit",
        not r["passed"] and has(r["violations"], "net exposure") and loose["passed"],
        f"net=${r['net_exposure']:,.0f} violations={r['violations']}",
    )


# ── 2. Sector exposure ────────────────────────────────────────────────────────
def test_sector_exposure():
    # Two long financials at 10% each → +20% net to Financials.
    book = [pead("GS", "long", 10_000), pead("JPM", "long", 10_000)]
    tight = replace(LIMITS, net_exposure_limit=1.0, sector_net_exposure_limit=0.15)
    r = evaluate_risk(book, CAP, RISK_ON, limits=tight)

    # A hedged pair in the SAME sector nets to ~0 → should NOT breach.
    hedged = pair_legs("GS", "MS", "long", "short", 10_000, "GS-MS")
    rh = evaluate_risk(hedged, CAP, RISK_ON, limits=tight)
    check(
        "sector_exposure_limit",
        not r["passed"] and has(r["violations"], "financials") and rh["passed"],
        f"directional={r['violations']} | hedged_passes={rh['passed']}",
    )


# ── 3. Pair exposure ──────────────────────────────────────────────────────────
def test_pair_exposure():
    # One pair with oversized legs → per-pair gross breach.
    big = pair_legs("GS", "MS", "long", "short", 9_000, "GS-MS")  # 18% gross > 25%? no
    big = pair_legs("GS", "MS", "long", "short", 14_000, "GS-MS")  # 28% gross > 25% per-pair
    # bypass the single-position check to isolate the per-pair check
    r = evaluate_risk(big, CAP, RISK_ON, limits=replace(LIMITS, single_position_limit=0.20))
    per_pair_ok = has(r["violations"], "per-pair")

    # Many pairs → total pairs exposure breach.
    book = (
        pair_legs("GS", "MS", "long", "short", 10_000, "GS-MS")
        + pair_legs("JPM", "BAC", "long", "short", 10_000, "JPM-BAC")
        + pair_legs("XOM", "CVX", "long", "short", 10_000, "XOM-CVX")
    )  # 60% pairs gross
    rt = evaluate_risk(book, CAP, RISK_ON, limits=replace(LIMITS, pair_total_exposure_limit=0.50))
    total_ok = has(rt["violations"], "total pairs")
    check(
        "pair_exposure_limits", per_pair_ok and total_ok, f"per_pair={per_pair_ok} total={total_ok}"
    )


# ── 4. Maximum drawdown protection ────────────────────────────────────────────
def test_max_drawdown():
    # Large gross → estimated drawdown = gross*15%. 100% gross → ~15% dd.
    book = [pead(f"T{i}", "long", 10_000) for i in range(10)]  # 100% gross (cap relaxed)
    relaxed = replace(
        LIMITS,
        single_position_limit=1.0,
        gross_exposure_limit=2.0,
        net_exposure_limit=2.0,
        max_drawdown_limit=0.10,
    )  # 15% > 10%
    r = evaluate_risk(book, CAP, RISK_ON, limits=relaxed)
    check(
        "max_drawdown_protection",
        not r["passed"] and has(r["violations"], "drawdown") and r["max_drawdown"] > 0.10,
        f"max_dd={r['max_drawdown']:.3f} violations~drawdown={has(r['violations'], 'drawdown')}",
    )


# ── 5. Maximum portfolio risk (VaR) ───────────────────────────────────────────
def test_max_portfolio_risk():
    # PEAD vol assumption is high (0.25); enough notional breaches the VaR budget.
    book = [pead(f"P{i}", "long", 10_000) for i in range(6)]
    relaxed = replace(
        LIMITS,
        single_position_limit=1.0,
        gross_exposure_limit=2.0,
        net_exposure_limit=2.0,
        max_drawdown_limit=1.0,
        var_limit_pct=0.005,
    )
    r = evaluate_risk(book, CAP, RISK_ON, limits=relaxed)
    check(
        "max_portfolio_risk_var",
        not r["passed"] and has(r["violations"], "var") and r["var_95"] > 0,
        f"var=${r['var_95']:,.0f} violations={[v for v in r['violations'] if 'VaR' in v]}",
    )


# ── 6. Correlation check ──────────────────────────────────────────────────────
def test_correlation():
    rs = np.random.RandomState(42)
    base = np.cumsum(rs.randn(70)) + 100

    class FakePrices:
        def get_closes(self, ticker, lookback_days=60):
            if ticker == "AAA":
                return list(base)
            if ticker == "BBB":
                return list(base + rs.randn(70) * 0.01)  # almost identical → high corr
            return list(np.cumsum(rs.randn(70)) + 100)  # independent

    book = [pead("AAA", "long", 5_000), pead("BBB", "long", 5_000), pead("CCC", "long", 5_000)]
    v = check_correlation(book, FakePrices(), limit=0.80, lookback=60)
    flagged_pair = has(v, "AAA") and has(v, "BBB")
    not_flag_indep = not has(v, "CCC")
    check("correlation_check", flagged_pair and not_flag_indep, f"violations={v}")


# ── 7. Clean market-neutral book passes everything ────────────────────────────
def test_clean_book_passes():
    book = pair_legs("GS", "MS", "long", "short", 10_000, "GS-MS") + [pead("NVDA", "long", 4_000)]
    r = evaluate_risk(book, CAP, RISK_ON)  # default limits
    check(
        "clean_book_passes",
        r["passed"] and not r["violations"],
        f"passed={r['passed']} net=${r['net_exposure']:,.0f} gross=${r['gross_exposure']:,.0f}",
    )


# ── 8. Sizing helpers ─────────────────────────────────────────────────────────
def test_sizing():
    eq = equal_weight(6, gross_cap=1.20, single_cap=0.10)  # 1.2/6=0.20 → capped 0.10
    cw = confidence_weights(
        [0.9, 0.1], gross_cap=0.20, single_cap=0.10
    )  # 0.18,0.02 → capped 0.10,0.02
    ok = (
        abs(eq - 0.10) < 1e-9
        and abs(cw[0] - 0.10) < 1e-9
        and abs(cw[1] - 0.02) < 1e-9
        and notional(0.05, 100_000) == 5000.0
    )
    check("sizing_helpers", ok, f"equal={eq} conf={cw}")


# ── 9. Covariance VaR: a hedged pair nets to far lower risk ───────────────────
class CorrelatedPrices:
    """A,B share a common random walk (corr ~ 0.99); C,D are independent."""

    def __init__(self, n=300, seed=7):
        rs = np.random.RandomState(seed)
        common = np.cumsum(rs.randn(n)) * 0.5
        self._series = {
            "AAA": 100 + common + rs.randn(n) * 0.05,
            "BBB": 100 + common + rs.randn(n) * 0.05,  # ~ identical to AAA
            "CCC": 100 + np.cumsum(rs.randn(n)) * 0.5,  # independent
            "DDD": 100 + np.cumsum(rs.randn(n)) * 0.5,  # independent
        }

    def get_closes(self, ticker, lookback_days=60):
        s = self._series.get(ticker)
        return list(s[-lookback_days:]) if s is not None else []


def test_covariance_var_nets_hedged_pair():
    px = CorrelatedPrices()
    hedged = [
        {
            "ticker": "AAA",
            "side": "long",
            "strategy": "pairs",
            "size_usd": 10_000,
            "pair_id": "AB",
            "leg": "a",
        },
        {
            "ticker": "BBB",
            "side": "short",
            "strategy": "pairs",
            "size_usd": 10_000,
            "pair_id": "AB",
            "leg": "b",
        },
    ]
    directional = [
        {"ticker": "AAA", "side": "long", "strategy": "pead", "size_usd": 10_000},
        {"ticker": "BBB", "side": "long", "strategy": "pead", "size_usd": 10_000},
    ]
    var_hedged = compute_portfolio_var(hedged, px)
    var_directional = compute_portfolio_var(directional, px)
    # netting: the long/short of two near-identical names should be far smaller
    ok = var_hedged > 0 and var_directional > 0 and var_hedged < 0.30 * var_directional
    check(
        "covariance_var_nets_hedged_pair",
        ok,
        f"hedged=${var_hedged:,.0f} vs directional=${var_directional:,.0f} "
        f"(ratio {var_hedged / var_directional:.2f})",
    )


def test_covariance_var_native_float():
    px = CorrelatedPrices()
    book = [{"ticker": "AAA", "side": "long", "strategy": "pead", "size_usd": 10_000}]
    v = compute_portfolio_var(book, px)
    check(
        "covariance_var_native_float",
        type(v) is float and np.isfinite(v),
        f"type={type(v).__name__} val={v}",
    )


def test_var_fallback_on_short_history():
    class ShortPrices:
        def get_closes(self, ticker, lookback_days=60):
            return [100.0, 101.0, 102.0]  # 2 returns < min_obs → must fall back

    book = [{"ticker": "AAA", "side": "long", "strategy": "pead", "size_usd": 10_000}]
    v = compute_portfolio_var(book, ShortPrices())
    check(
        "var_fallback_short_history",
        abs(v - _var_fixed(book)) < 1e-9,
        f"got=${v:,.2f} fixed=${_var_fixed(book):,.2f}",
    )


# ── 10. Realized max drawdown (not a rescaled gross number) ────────────────────
class DrawdownPrices:
    """One name peaks at 130 then troughs at 100 (~23% drawdown); others flat."""

    def __init__(self):
        up = np.linspace(100, 130, 30)
        down = np.linspace(130, 100, 30)[1:]
        flat = np.full(40, 100.0)
        self.path = np.concatenate([up, down, flat])

    def get_closes(self, ticker, lookback_days=60):
        if ticker == "DROP":
            return list(self.path)
        return list(np.full(self.path.size, 100.0))  # flat → no contribution


def test_realized_max_drawdown():
    px = DrawdownPrices()
    book = [{"ticker": "DROP", "side": "long", "strategy": "pead", "size_usd": 100_000}]
    realized = compute_max_drawdown(book, 100_000.0, px)  # ~0.231
    proxy = _drawdown_proxy(book, 100_000.0)  # 100% gross → 0.15
    expected = (130 - 100) / 130
    ok = (
        abs(realized - expected) < 0.02 and abs(realized - proxy) > 0.05 and type(realized) is float
    )
    check(
        "realized_max_drawdown",
        ok,
        f"realized={realized:.3f} (≈{expected:.3f}) vs proxy={proxy:.3f}",
    )


class HedgedDrawdownPrices:
    """AA and BB follow the same peak/trough path (highly correlated)."""

    def __init__(self):
        up = np.linspace(100, 130, 30)
        down = np.linspace(130, 100, 30)[1:]
        flat = np.full(40, 100.0)
        base = np.concatenate([up, down, flat])
        self.A = base
        self.B = base + 0.01  # essentially identical

    def get_closes(self, ticker, lookback_days=60):
        return list(self.A if ticker == "AA" else self.B)


def test_drawdown_hedged_pair_nets():
    px = HedgedDrawdownPrices()
    hedged = [
        {
            "ticker": "AA",
            "side": "long",
            "strategy": "pairs",
            "size_usd": 100_000,
            "pair_id": "AB",
            "leg": "a",
        },
        {
            "ticker": "BB",
            "side": "short",
            "strategy": "pairs",
            "size_usd": 100_000,
            "pair_id": "AB",
            "leg": "b",
        },
    ]
    directional = [{"ticker": "AA", "side": "long", "strategy": "pead", "size_usd": 100_000}]
    dd_hedged = compute_max_drawdown(hedged, 100_000.0, px)
    dd_directional = compute_max_drawdown(directional, 100_000.0, px)
    check(
        "drawdown_hedged_pair_nets",
        dd_hedged < 0.02 and dd_directional > 0.15 and dd_hedged < dd_directional,
        f"hedged={dd_hedged:.3f} vs directional={dd_directional:.3f}",
    )


def test_drawdown_fallback_short_history():
    class ShortPrices:
        def get_closes(self, ticker, lookback_days=60):
            return [100.0, 101.0]  # 1 return < min_obs → fall back to proxy

    book = [{"ticker": "DROP", "side": "long", "strategy": "pead", "size_usd": 50_000}]
    v = compute_max_drawdown(book, 100_000.0, ShortPrices())
    check(
        "drawdown_fallback_short_history",
        abs(v - _drawdown_proxy(book, 100_000.0)) < 1e-9,
        f"got={v:.4f} proxy={_drawdown_proxy(book, 100_000.0):.4f}",
    )


# ── 11. Dynamic sector classification from fundamentals ───────────────────────
def test_dynamic_sector_classification():
    from risk.sectors import SECTOR_MAP, sector_of

    class FundProvider:
        def get_fundamentals(self, ticker):
            return {"sector": "Energy"} if ticker == "ZZZ" else {}

    prov = FundProvider()
    ok = (
        "ZZZ" not in SECTOR_MAP
        and sector_of("GS") == "Financials"  # static map still wins
        and sector_of("ZZZ", prov) == "Energy"  # fundamentals fallback
        and sector_of("ZZZ") == "Unknown"  # no provider → Unknown
    )
    check(
        "dynamic_sector_classification",
        ok,
        f"GS={sector_of('GS')} ZZZ+prov={sector_of('ZZZ', prov)} ZZZ={sector_of('ZZZ')}",
    )


def test_dynamic_sector_counts_against_limit():
    class Prov:
        def get_closes(self, ticker, lookback_days=60):
            return []  # force VaR/drawdown to fall back

        def get_fundamentals(self, ticker):
            return {"sector": "Energy"}  # unmapped name → Energy

    book = [pead("ZZZ", "long", 10_000)]  # 10% long, not in static map
    tight = replace(
        LIMITS, sector_net_exposure_limit=0.05, single_position_limit=0.5, net_exposure_limit=1.0
    )
    r = evaluate_risk(book, CAP, RISK_ON, price_provider=Prov(), limits=tight)
    check(
        "dynamic_sector_counts_against_limit",
        not r["passed"] and has(r["violations"], "energy"),
        f"violations={r['violations']}",
    )


# ── 12. Correlation check enabled: flags, trivial cost, no EODHD ──────────────
def test_correlation_enabled_cost_and_scope():
    from connectors.cache import SharedCache
    from connectors.market_data import MarketDataService

    n = 90
    common = np.cumsum(np.random.RandomState(3).randn(n)) * 0.5  # shared trend → correlated

    class CountingPolygon:
        def __init__(self):
            self.calls = []

        def get_closes(self, ticker, lookback_days=60):
            self.calls.append((ticker, lookback_days))
            seed = zlib.crc32(ticker.encode()) % (2**32)
            return list(100 + common + np.random.RandomState(seed).randn(n) * 0.01)

        def get_news(self, ticker, limit=10):
            return []

    class CountingEODHD:
        def __init__(self):
            self.calls = 0

        def get_earnings_calendar(self, lookback_days):
            self.calls += 1
            return []

        def get_fundamentals(self, ticker):
            self.calls += 1
            return {}

    class FRED:
        def get_series_latest(self, series_id, fallback=0.0):
            return fallback

    poly, eod = CountingPolygon(), CountingEODHD()
    svc = MarketDataService(polygon=poly, eodhd=eod, fred=FRED(), cache=SharedCache())

    # Three correlated, statically-mapped names (so sector needs no fundamentals).
    book = [pead("GS", "long", 5_000), pead("MS", "long", 5_000), pead("KO", "long", 5_000)]
    enabled = replace(
        LIMITS,
        correlation_enabled=True,
        correlation_lookback=60,
        correlation_limit=0.80,
        returns_lookback=60,
        net_exposure_limit=1.0,
        sector_net_exposure_limit=1.0,
    )
    r = evaluate_risk(book, CAP, RISK_ON, price_provider=svc, limits=enabled)

    flagged = has(r["violations"], "correlation")
    no_eodhd = eod.calls == 0  # correlation/VaR/drawdown never touch EODHD
    # VaR + drawdown + correlation all share the cache → one Polygon fetch per name.
    trivial = len(poly.calls) == 3 and all(lb == 60 for _, lb in poly.calls)
    check(
        "correlation_enabled_cost_and_scope",
        flagged and no_eodhd and trivial,
        f"flagged={flagged} eodhd_calls={eod.calls} polygon_calls={poly.calls}",
    )


def test_correlation_disabled_by_default_skips():
    # With the flag off, the correlation check is skipped even if a provider exists.
    class Prov:
        def __init__(self):
            self.closes = 0

        def get_closes(self, ticker, lookback_days=60):
            self.closes += 1
            return list(100 + np.cumsum(np.random.RandomState(1).randn(80)))

    prov = Prov()
    book = [pead("GS", "long", 5_000), pead("MS", "long", 5_000)]
    off = replace(LIMITS, correlation_enabled=False, returns_lookback=60, net_exposure_limit=1.0)
    r = evaluate_risk(book, CAP, RISK_ON, price_provider=prov, limits=off)
    check(
        "correlation_disabled_skips",
        not has(r["violations"], "correlation"),
        f"violations={r['violations']}",
    )


def test_gp_exempt_from_correlation_but_pead_not():
    # Two highly correlated same-sector names. The correlation gate must REJECT them as
    # a pead book but EXEMPT them as a gp factor book (per correlation_check_strategies).
    rs = np.random.RandomState(11)
    base = np.cumsum(rs.randn(70)) + 100

    class Prices:
        def get_closes(self, ticker, lookback_days=60):
            seed = zlib.crc32(ticker.encode()) % (2**32)
            return list(base + np.random.RandomState(seed).randn(70) * 0.01)  # ~identical → corr~1

        def get_fundamentals(self, ticker):
            return {}  # sector Unknown → excluded from the sector check (isolates correlation)

    enabled = replace(
        LIMITS,
        correlation_enabled=True,
        correlation_limit=0.80,
        correlation_lookback=60,
        returns_lookback=60,
        net_exposure_limit=1.0,
        sector_net_exposure_limit=1.0,
        var_limit_pct=1.0,
        max_drawdown_limit=1.0,
    )
    corr_names = [
        {"ticker": "CLSK", "side": "short", "size_usd": 2_000.0, "weight": 0.02},
        {"ticker": "MARA", "side": "short", "size_usd": 2_000.0, "weight": 0.02},
    ]
    gp_book = [dict(s, strategy="gp") for s in corr_names]
    pead_book = [dict(s, strategy="pead") for s in corr_names]

    r_gp = evaluate_risk(gp_book, CAP, RISK_ON, price_provider=Prices(), limits=enabled)
    r_pead = evaluate_risk(pead_book, CAP, RISK_ON, price_provider=Prices(), limits=enabled)
    ok = not has(r_gp["violations"], "correlation") and has(r_pead["violations"], "correlation")
    check(
        "gp_exempt_from_correlation_but_pead_not",
        ok,
        f"gp={[v for v in r_gp['violations'] if 'orrelation' in v]} "
        f"pead={[v for v in r_pead['violations'] if 'orrelation' in v]}",
    )


def test_gp_exempt_from_drawdown_gate_but_pead_not():
    # A book whose long leg crashes while its short leg rallies -> big peak-to-trough
    # book drawdown (> 25%). The PRE-TRADE DD gate must EXEMPT it as a gp factor book
    # but still REJECT it as a pead book; the DD is still computed/reported for gp.
    class DDPrices:
        def get_closes(self, ticker, lookback_days=60):
            n = 80
            arr = np.linspace(1.0, 0.6, n) if ticker == "LQ" else np.linspace(1.0, 1.4, n)
            return list(100.0 * arr)

        def get_fundamentals(self, ticker):
            return {}  # sector Unknown -> excluded from the sector check

    limits = replace(
        LIMITS,
        max_drawdown_limit=0.25,
        returns_lookback=80,
        returns_min_obs=30,
        single_position_limit=1.0,
        net_exposure_limit=1.0,
        sector_net_exposure_limit=1.0,
        var_limit_pct=1.0,
        correlation_enabled=False,  # isolate the DD gate
    )
    names = [
        {"ticker": "LQ", "side": "long", "size_usd": 50_000.0, "weight": 0.5},
        {"ticker": "SQ", "side": "short", "size_usd": 50_000.0, "weight": 0.5},
    ]
    gp_book = [dict(s, strategy="gp") for s in names]
    pead_book = [dict(s, strategy="pead") for s in names]

    r_gp = evaluate_risk(gp_book, CAP, RISK_ON, price_provider=DDPrices(), limits=limits)
    r_pead = evaluate_risk(pead_book, CAP, RISK_ON, price_provider=DDPrices(), limits=limits)
    ok = not has(r_gp["violations"], "drawdown") and has(r_pead["violations"], "drawdown")
    ok &= r_gp["max_drawdown"] > 0.25  # still COMPUTED + reported for gp (just not enforced)
    check(
        "gp_exempt_from_drawdown_gate_but_pead_not",
        ok,
        f"gp_dd={r_gp['max_drawdown']:.2f} gp_v={[v for v in r_gp['violations'] if 'drawdown' in v]}",
    )


# ── Boundary tolerance (2026-07-02 abort regression) ──────────────────────────
def test_position_at_cap_passes_with_nonround_equity():
    # With a NON-ROUND equity, a position sized AT the single-position cap must PASS.
    from risk.sizing import floor_to_cents

    cap_eq = 100_597.55  # the live equity from the run-2026-07-02 abort
    lim = LIMITS.single_position_limit  # 10%
    relaxed = replace(
        LIMITS, net_exposure_limit=1.0, gross_exposure_limit=1.0, sector_net_exposure_limit=1.0
    )
    # (a1) the FLOORED cap size (what portfolio_agent now produces) passes cleanly.
    floored = {
        "ticker": "AAPL",
        "weight": lim,
        "side": "long",
        "strategy": "pead",
        "size_usd": floor_to_cents(cap_eq * lim),
    }
    r1 = evaluate_risk([floored], cap_eq, RISK_ON, limits=relaxed)
    # (a2) even the PRE-FIX round-half-up value (10.000005%) passes via the tolerance backstop.
    rounded = {
        "ticker": "AAPL",
        "weight": lim,
        "side": "long",
        "strategy": "pead",
        "size_usd": round(cap_eq * lim, 2),
    }
    r2 = evaluate_risk([rounded], cap_eq, RISK_ON, limits=relaxed)
    check(
        "position_at_cap_passes_nonround_equity",
        r1["passed"] and r2["passed"],
        f"floored={r1['violations']} rounded={r2['violations']}",
    )


def test_genuine_over_cap_still_flagged():
    # (b) The tolerance is NOT a loophole: a real 12% position is still flagged.
    cap_eq = 100_597.55
    relaxed = replace(
        LIMITS, net_exposure_limit=1.0, gross_exposure_limit=1.0, sector_net_exposure_limit=1.0
    )
    over = {
        "ticker": "AAPL",
        "weight": 0.12,
        "side": "long",
        "strategy": "pead",
        "size_usd": round(cap_eq * 0.12, 2),
    }  # 12% >> 10% cap
    r = evaluate_risk([over], cap_eq, RISK_ON, limits=relaxed)
    check(
        "genuine_over_cap_still_flagged",
        not r["passed"] and has(r["violations"], "exceeds limit"),
        f"violations={r['violations']}",
    )


def _gp_book(n, size=1000.0):
    return [
        {
            "ticker": f"G{i}",
            "side": "long" if i % 2 == 0 else "short",
            "strategy": "gp",
            "size_usd": size,
            "weight": size / CAP,
        }
        for i in range(n)
    ]


def test_gp_position_cap_separate_from_pead_pairs():
    # The GP quality book uses its own (60) position cap; pead/pairs keep the 10-cap.
    def has_count(r):
        return any("positions — limit is" in v for v in r["violations"])

    r30 = evaluate_risk(_gp_book(30), CAP, RISK_ON)  # 30 gp names <= 60 -> no count breach
    r61 = evaluate_risk(_gp_book(61), CAP, RISK_ON)  # 61 gp names > 60 -> breach
    pead11 = [
        {"ticker": f"P{i}", "side": "long", "strategy": "pead", "size_usd": 500.0, "weight": 0.005}
        for i in range(11)
    ]
    rp = evaluate_risk(pead11, CAP, RISK_ON)  # 11 pead names > 10 -> breach (unchanged)
    ok = (not has_count(r30)) and has_count(r61) and has_count(rp)
    check(
        "gp_position_cap_separate_from_pead_pairs", ok, f"r30={has_count(r30)} r61={has_count(r61)}"
    )


if __name__ == "__main__":
    test_net_exposure()
    test_sector_exposure()
    test_pair_exposure()
    test_max_drawdown()
    test_max_portfolio_risk()
    test_correlation()
    test_clean_book_passes()
    test_sizing()
    test_covariance_var_nets_hedged_pair()
    test_covariance_var_native_float()
    test_var_fallback_on_short_history()
    test_realized_max_drawdown()
    test_drawdown_hedged_pair_nets()
    test_drawdown_fallback_short_history()
    test_dynamic_sector_classification()
    test_dynamic_sector_counts_against_limit()
    test_correlation_enabled_cost_and_scope()
    test_correlation_disabled_by_default_skips()
    test_gp_exempt_from_correlation_but_pead_not()
    test_gp_exempt_from_drawdown_gate_but_pead_not()
    test_position_at_cap_passes_with_nonround_equity()
    test_genuine_over_cap_still_flagged()
    test_gp_position_cap_separate_from_pead_pairs()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} risk-management checks passed")
    sys.exit(0 if passed == len(results) else 1)
