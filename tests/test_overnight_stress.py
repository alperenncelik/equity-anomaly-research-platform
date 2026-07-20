"""test_overnight_stress.py -- EXPLORATORY overnight stress test (network-free).

Synthetic daily-OHLCV panel with a PERSISTENT overnight edge (high-overnight names also drift up).
Covers: the flat-bps cost override scales charged cost and monotonically reduces net Sharpe; the
ADV filter shrinks the eligible universe as it rises; book-notional scaling raises per-name size
and cost; leg-characteristic + correlation helpers; breakeven interpolation; and JSON-safety of the
full study payload.
"""

import json
import sys

from microlite.engine import MicroLiteBacktester, overnight_scorer
from microlite.panel import build_ohlcv_panel
from microlite.stress import (
    FlatBpsCostModel,
    breakeven_cost_bps,
    leg_characteristics,
)
from peadmc.costs import ADVCostModel
from surprise.robustness import _corr

sys.path.insert(0, ".")
from datetime import date, timedelta  # noqa: E402

from scripts.run_overnight_stress import run_overnight_stress_study  # noqa: E402

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _weekdays(a: str, b: str) -> list:
    d, end, out = date.fromisoformat(a), date.fromisoformat(b), []
    while d <= end:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _bar(d, open_, close, vol):
    return {"date": d, "open": open_, "close": close, "adj_close": close, "volume": vol}


def _edge_panel(dates, N=60, dollar_vol_by_col=None):
    """Persistent overnight edge: name j (relative to the mid) gaps its OPEN and drifts its CLOSE in
    the SAME direction proportional to (j - mid). overnight_scorer LONGS high-j (which drift UP) and
    SHORTS low-j (drift DOWN) -> a real positive gross edge that costs erode monotonically. SPY flat.
    dollar_vol_by_col(j) overrides raw volume so the ADV filter / size sort can be exercised."""
    names = [f"N{j:02d}" for j in range(N)]
    tickers = [*names, "SPY"]
    mid = (N - 1) / 2.0
    bt = {}
    for j, tk in enumerate(tickers):
        rows, prev_close = [], 100.0
        drift = 0.0 if tk == "SPY" else 0.0006 * (j - mid) / mid  # close-to-close daily drift
        gap = 0.0 if tk == "SPY" else 0.0008 * (j - mid) / mid  # overnight gap (same sign)
        vol = 5_000_000.0 if (dollar_vol_by_col is None or tk == "SPY") else float(dollar_vol_by_col(j))
        for i, d in enumerate(dates):
            open_ = prev_close * (1.0 + gap) if i else prev_close
            close = prev_close * (1.0 + drift) if i else prev_close
            rows.append(_bar(d, open_, close, vol))
            prev_close = close
        bt[tk] = rows
    return build_ohlcv_panel(bt, tickers, "SPY"), names


def test_flatbps_override_scales_and_reduces_sharpe():
    # (a) FlatBpsCostModel charges EXACTLY bps of notional; (b) across the grid net Sharpe is
    # monotonically non-increasing as flat cost rises (real edge eroded by cost, never raised).
    c = FlatBpsCostModel(40.0)
    ok = abs(c.fill_cost(10_000.0, 2, None) - 10_000.0 * 40.0 / 1e4) < 1e-9  # exactly 40 bps
    ok &= abs(c.fill_cost(10_000.0, 2, None) - 2.0 * FlatBpsCostModel(20.0).fill_cost(10_000.0, 2, None)) < 1e-9  # linear
    dates = _weekdays("2016-01-01", "2019-12-31")
    panel, names = _edge_panel(dates)
    sectors = {tk: "Tech" for tk in names}
    sharpes = []
    for bps in (15.0, 25.0, 40.0, 60.0, 80.0):
        r = MicroLiteBacktester(panel, sectors, overnight_scorer(), adv_cost=FlatBpsCostModel(bps), rebalance_days=5, warmup=25).run("2016-01-01")
        sharpes.append(r.summary["net_sharpe"])
    ok &= all(s is not None for s in sharpes) and sharpes[0] > 0.0  # baseline edge is real
    ok &= all(sharpes[i + 1] <= sharpes[i] + 1e-9 for i in range(len(sharpes) - 1))  # monotonically non-increasing
    check("flatbps_override_scales_and_reduces_sharpe", ok, f"sharpes={[round(s, 3) for s in sharpes]}")


def test_adv_filter_shrinks_universe():
    # Names carry a spread of dollar volumes; raising min-ADV must monotonically shrink the eligible
    # (priceable+tradeable) universe reported per rebalance.
    dates = _weekdays("2016-01-01", "2018-12-31")
    # wide ADV spread: raw shares (j+1)*50k/100 at price ~100 -> dollar volume ~ (j+1) * 50k .. 3M
    panel, names = _edge_panel(dates, N=60, dollar_vol_by_col=lambda j: (j + 1) * 50_000.0 / 100.0)
    sectors = {tk: "Tech" for tk in names}
    univ = []
    for adv in (1e5, 1e6, 5e6, 25e6):
        r = MicroLiteBacktester(panel, sectors, overnight_scorer(), adv_cost=ADVCostModel(), rebalance_days=5, min_adv_dollars=adv, warmup=25).run("2016-01-01")
        univ.append(r.summary["mean_eligible_universe"])
    ok = all(u is not None for u in univ)
    ok &= all(univ[i + 1] <= univ[i] + 1e-9 for i in range(len(univ) - 1))  # non-increasing
    ok &= univ[0] > univ[-1]  # strictly fewer names survive the highest floor
    check("adv_filter_shrinks_universe", ok, f"universe={[round(u, 1) for u in univ]}")


def test_notional_scaling_raises_size_and_cost():
    # With real ADV impact active, scaling the book notional up must raise both the per-name notional
    # and the realized cost in bps of traded notional (participation grows).
    dates = _weekdays("2016-01-01", "2018-12-31")
    panel, names = _edge_panel(dates, N=60, dollar_vol_by_col=lambda j: 1_000_000.0)  # finite, equal ADV so impact bites
    sectors = {tk: "Tech" for tk in names}
    small = MicroLiteBacktester(panel, sectors, overnight_scorer(), adv_cost=ADVCostModel(), rebalance_days=5, initial_capital=1e5, warmup=25).run("2016-01-01")
    big = MicroLiteBacktester(panel, sectors, overnight_scorer(), adv_cost=ADVCostModel(), rebalance_days=5, initial_capital=1e7, warmup=25).run("2016-01-01")
    ss, bs = small.summary, big.summary
    ok = bs["target_notional_per_name_usd"] > ss["target_notional_per_name_usd"] * 50  # 100x book -> 100x/name
    ok &= bs["cost_bps_of_traded"] is not None and ss["cost_bps_of_traded"] is not None
    ok &= bs["cost_bps_of_traded"] > ss["cost_bps_of_traded"]  # bigger orders -> higher participation -> higher bps
    check("notional_scaling_raises_size_and_cost", ok, f"per_name {ss['target_notional_per_name_usd']:.0f}->{bs['target_notional_per_name_usd']:.0f} bps {ss['cost_bps_of_traded']:.1f}->{bs['cost_bps_of_traded']:.1f}")


def test_leg_characteristics_and_correlation():
    # leg_characteristics reflects a hand-built long/short split; _corr identity=1, orthogonal~0.
    dates = _weekdays("2016-01-01", "2016-06-30")
    N = 10
    names = [f"X{j}" for j in range(N)]
    tickers = [*names, "SPY"]
    bt = {}
    for j, tk in enumerate(tickers):
        rows, c = [], 100.0 + 10.0 * j  # price rises with j
        vol = 5_000_000.0 if tk == "SPY" else (j + 1) * 1_000_000.0  # dollar volume rises with j
        for i, d in enumerate(dates):
            c = c * (1.0 + 0.001 * (((i + j) % 5) - 2)) if i else c
            rows.append(_bar(d, c, c, vol / c))  # vol arg is raw shares -> dollar_vol = close*shares = vol
        bt[tk] = rows
    panel = build_ohlcv_panel(bt, tickers, "SPY")
    # long = high-index (high $vol, high price); short = low-index
    holdings = [{"date": panel.dates[-1], "longs": ["X7", "X8", "X9"], "shorts": ["X0", "X1", "X2"]}]
    lc = leg_characteristics(panel, holdings, lookback=21)
    ok = lc["long"]["median_dollar_volume"] > lc["short"]["median_dollar_volume"]
    ok &= lc["long"]["median_price"] > lc["short"]["median_price"]
    ok &= lc["long"]["median_market_cap"] is None  # unavailable, not fabricated
    ok &= lc["long"]["n_leg_observations"] == 3
    a = [((i % 7) - 3) * 0.01 for i in range(30)]  # _corr needs >= 20 overlapping rows
    ok &= abs((_corr(a, a) or 0.0) - 1.0) < 1e-9  # identity
    ok &= abs((_corr(a, [-v for v in a]) or 0.0) + 1.0) < 1e-9  # perfect anti-correlation
    ok &= _corr(a, [1.0] * 30) is None  # zero-variance -> None (safe)
    check("leg_characteristics_and_correlation", ok, f"long_dv={lc['long']['median_dollar_volume']:.0f} short_dv={lc['short']['median_dollar_volume']:.0f}")


def test_breakeven_interpolation():
    ok = abs(breakeven_cost_bps([15, 25, 40], [0.4, 0.2, -0.2]) - 32.5) < 1e-6  # crosses at 25 + 15*(0.2/0.4)
    ok &= breakeven_cost_bps([15, 25], [0.4, 0.2]) is None  # never crosses -> None
    ok &= breakeven_cost_bps([15, 25], [-0.1, -0.3]) is None  # already negative -> None
    check("breakeven_interpolation", ok, "")


def test_study_json_safe_and_shaped():
    dates = _weekdays("2015-01-01", "2019-12-31")
    panel, names = _edge_panel(dates, N=60, dollar_vol_by_col=lambda j: (j + 1) * 100_000.0)
    sectors = {tk: "Tech" for tk in names}
    payload, conclusion = run_overnight_stress_study(panel, sectors, start="2015-01-01", git_commit="deadbeef")
    s = json.dumps(payload)  # must be JSON-safe (native floats / None)
    ok = payload["exploratory"] is True and payload["registered"] is False
    ok &= len(payload["cost_sensitivity"]["grid"]) == 5
    ok &= len(payload["liquidity"]["grid"]) == 4 and len(payload["capacity"]["grid"]) == 4
    ok &= all("mean_eligible_universe" in g for g in payload["liquidity"]["grid"])
    ok &= all("target_notional_per_name_usd" in g for g in payload["capacity"]["grid"])
    ok &= payload["characteristic_proxy"]["legs"]["long"]["median_market_cap"] is None
    ok &= "overnight_vs_low_volatility" in payload["characteristic_proxy"]["spread_return_correlations"]
    ok &= isinstance(conclusion, str) and "GO" not in conclusion.upper().split() and "DSR" not in s
    check("study_json_safe_and_shaped", ok, f"len(json)={len(s)}")


def _run_all():
    test_flatbps_override_scales_and_reduces_sharpe()
    test_adv_filter_shrinks_universe()
    test_notional_scaling_raises_size_and_cost()
    test_leg_characteristics_and_correlation()
    test_breakeven_interpolation()
    test_study_json_safe_and_shaped()


if __name__ == "__main__":
    _run_all()
    print(f"\n{sum(1 for _, ok in results if ok)}/{len(results)} PASS")
