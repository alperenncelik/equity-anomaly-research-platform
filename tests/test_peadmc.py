"""test_peadmc.py -- OFFLINE tests for the C2 small/mid-cap PEAD book. Network-free: synthetic
EarningsEvents + a FakeMD (get_closes_asof + get_bars_asof). Covers the ADV cost model (half
-spread + sqrt-impact, participation cap, stress mult), the engine event loop (open/close, ADV
cap binding, no-ADV skip, side filter, entry timing), the 5-bar verdict, and an end-to-end
walk-forward smoke run (hedged-long headline + secondaries + stress).
"""

from __future__ import annotations

from datetime import date, timedelta

from peadbt.events import EarningsEvent
from peadmc.costs import ADVCostModel
from peadmc.engine import PeadMcBacktester
from peadmc.walkforward import PeadMcWalkForward, evaluate_verdict

_BASE = date(2020, 1, 1)


class FakeMD:
    """Deterministic prices: each name drifts up `drift`/day from 100 (SPY from 300)."""

    def __init__(self, drift: float = 0.001, volume: float = 1_000_000.0):
        self.drift = drift
        self.volume = volume

    def _px(self, ticker: str, d) -> float:
        dd = d if isinstance(d, date) else date.fromisoformat(str(d)[:10])
        days = (dd - _BASE).days
        base = 300.0 if ticker == "SPY" else 100.0
        return base * (1.0 + self.drift * days)

    def get_closes_asof(self, ticker, d, n):
        return [self._px(ticker, d)]

    def get_bars_asof(self, ticker, d, n):
        dd = d if isinstance(d, date) else date.fromisoformat(str(d)[:10])
        return [
            {"close": self._px(ticker, dd - timedelta(days=i)), "volume": self.volume}
            for i in range(n)
        ][::-1]


def _ev(ticker, rd_iso, surprise):
    d = date.fromisoformat(rd_iso)
    return EarningsEvent(ticker, d, True, True, 1.0 + surprise, 1.0, surprise)


# -- ADV cost model ------------------------------------------------------------


def test_adv_cost_model():
    c = ADVCostModel()
    # tier3 $1000 order vs $50k ADV: 40bps half-spread + 10*sqrt(0.02)=1.414bps impact
    cost = c.fill_cost(1000.0, 3, 50_000.0)
    assert abs(cost - 1000.0 * (40.0 + 10.0 * (0.02**0.5)) / 1e4) < 1e-9
    # participation cap: 10% of ADV
    capped, binding = c.cap_notional(1000.0, 5000.0)
    assert capped == 500.0 and binding is True
    assert c.cap_notional(100.0, 5000.0) == (100.0, False)
    assert c.cap_notional(1000.0, None) == (0.0, True)  # no ADV -> untradeable
    # stress doubles spread AND impact
    stress = ADVCostModel(spread_mult=2.0, impact_mult=2.0)
    assert stress.fill_cost(1000.0, 3, 50_000.0) > 1.9 * cost


# -- engine --------------------------------------------------------------------


def _bt(events, adv, tier=2, threshold=0.0, side_filter=None, md=None):
    key0 = (events[0].ticker, events[0].report_date.isoformat())
    tier_of = {(e.ticker, e.report_date.isoformat()): tier for e in events}
    adv_of = {(e.ticker, e.report_date.isoformat()): adv for e in events}
    return (
        PeadMcBacktester(
            md or FakeMD(),
            events,
            ADVCostModel(),
            tier_of,
            adv_of,
            surprise_threshold=threshold,
            hold_days=10,
            notional_pct=0.01,
            capital=100_000.0,
            side_filter=side_filter,
        ),
        key0,
    )


def test_engine_opens_and_profits_long():
    bt, _ = _bt([_ev("AAA", "2020-03-02", 0.1)], adv=1e8)
    res = bt.run("2020-02-01", "2020-04-30")
    assert res.summary["n_opened"] == 1
    assert len(res.round_trips) == 1
    assert res.round_trips[0]["side"] == "long"
    assert res.round_trips[0]["gross_pnl"] > 0  # rising price, long


def test_engine_adv_cap_binds():
    bt, _ = _bt([_ev("AAA", "2020-03-02", 0.1)], adv=5000.0)  # cap 500 < notional 1000
    res = bt.run("2020-02-01", "2020-04-30")
    assert res.round_trips[0]["capped"] is True
    assert res.summary["n_capped"] == 1


def test_engine_no_adv_skips():
    bt, _ = _bt([_ev("AAA", "2020-03-02", 0.1)], adv=None)
    res = bt.run("2020-02-01", "2020-04-30")
    assert res.summary["n_opened"] == 0
    assert res.summary["skipped"]["no_adv"] == 1
    assert res.round_trips == []


def test_engine_gross_cap():
    evs = [_ev(f"N{i}", "2020-03-02", 0.1) for i in range(5)]  # 5 long events, same day
    tier_of = {(e.ticker, e.report_date.isoformat()): 2 for e in evs}
    adv_of = {(e.ticker, e.report_date.isoformat()): 1e8 for e in evs}
    # cap gross at 0.02x capital = $2000; notional $1000 -> only 2 fit, rest gross_cap_full
    bt = PeadMcBacktester(
        FakeMD(),
        evs,
        ADVCostModel(),
        tier_of,
        adv_of,
        surprise_threshold=0.0,
        hold_days=10,
        notional_pct=0.01,
        capital=100_000.0,
        max_gross_exposure=0.02,
    )
    res = bt.run("2020-02-01", "2020-04-30")
    assert res.summary["n_opened"] == 2
    assert res.summary["skipped"]["gross_cap_full"] == 3


def test_engine_side_filter():
    bt, _ = _bt(
        [_ev("AAA", "2020-03-02", -0.1)], adv=1e8, side_filter="long"
    )  # short event, long-only
    res = bt.run("2020-02-01", "2020-04-30")
    assert res.summary["n_opened"] == 0  # short event filtered out


# -- verdict -------------------------------------------------------------------


def test_evaluate_verdict():
    good = {
        "net_sharpe": 0.5,
        "profit_factor": 1.2,
        "pct_positive_windows": 70.0,
        "max_drawdown": 0.10,
        "aligned_beta": 0.05,
    }
    assert evaluate_verdict(good)["go"] is True
    assert len(evaluate_verdict(good)["checks"]) == 5
    assert evaluate_verdict({**good, "net_sharpe": 0.1})["go"] is False
    assert evaluate_verdict({**good, "aligned_beta": None})["go"] is False


# -- end-to-end walk-forward smoke ---------------------------------------------


def test_walkforward_smoke():
    # ~430 business days -> 1 fold (IS 252 / embargo 5 / OOS 126); events in IS and OOS
    events = []
    d = date(2020, 2, 3)
    i = 0
    while d < date(2021, 8, 1):
        events.append(_ev(f"N{i % 7}", d.isoformat(), 0.1 if i % 3 else -0.1))
        d += timedelta(days=11)
        i += 1
    tier_of = {(e.ticker, e.report_date.isoformat()): 2 for e in events}
    adv_of = {(e.ticker, e.report_date.isoformat()): 1e8 for e in events}
    wf = PeadMcWalkForward(FakeMD(), events, tier_of, adv_of)
    res = wf.run("2020-01-01", "2021-09-01")
    assert res.folds  # at least one fold ran
    assert "checks" in res.verdict and len(res.verdict["checks"]) == 5
    assert "net_sharpe" in res.stitched_summary
    assert "gross_to_net_return_gap" in res.gross_summary  # gross-of-cost reported
    assert "dollar_neutral" in res.secondaries and "short_hedged" in res.secondaries
    assert "cost_2x" in res.stress
    assert res.participation["n_opened"] >= 0
