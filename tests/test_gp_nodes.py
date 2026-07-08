"""test_gp_nodes.py -- GP live-strategy graph wiring (network-free).

Asserts the live_strategies selector + run_kind cadence route correctly through
strategies_node / portfolio_node / execute_node: GP on a gp_rebalance run,
pead/pairs on a daily run; portfolio_node passes the GP basket through (no LLM);
execute_node DRY-RUN places no orders; a live GP rebalance submits the diff; and
the pead/pairs path is unchanged when selected.
"""

import sys
from types import SimpleNamespace

import connectors.order_builder as order_builder
import graph.nodes as nodes
from config.settings import get_settings

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _set_live(strats):
    get_settings().live_strategies = list(strats)


def _base_state(**kw):
    st = {
        "run_date": "2026-07-08",
        "capital_usd": 100_000.0,
        "briefing": "",
        "pairs_signals": [],
        "pead_signals": [],
        "macro_regime": {"regime": "neutral"},
        "portfolio_signals": [],
    }
    st.update(kw)
    return st


class _Broker:
    def __init__(self, positions=None):
        self._pos = positions or {}
        self.submitted = []

    def get_positions(self):
        return [SimpleNamespace(symbol=s, qty=str(q)) for s, q in self._pos.items()]

    def submit_orders(self, orders):
        self.submitted.extend(orders)
        return [
            {"ticker": o["ticker"], "filled": True, "order_id": "x", "error": None} for o in orders
        ]


def test_portfolio_node_passes_gp_through_on_rebalance():
    _set_live(["gp"])
    gp = [
        {"ticker": "AAA", "side": "long", "strategy": "gp", "size_usd": 5000.0, "weight": 0.05},
        {"ticker": "BBB", "side": "short", "strategy": "gp", "size_usd": 5000.0, "weight": 0.05},
    ]
    out = nodes.portfolio_node(_base_state(run_kind="gp_rebalance", gp_signals=gp))
    ok = out["portfolio_signals"] == gp  # passed through unchanged, no LLM
    check("portfolio_node_passes_gp_through_on_rebalance", ok, f"n={len(out['portfolio_signals'])}")


def test_portfolio_node_daily_ignores_gp_branch():
    # A daily run (run_kind unset) must NOT take the GP passthrough even if gp is live.
    _set_live(["gp"])
    called = {"llm": False}
    import agents.portfolio_agent as pa

    orig = pa.build_portfolio
    pa.build_portfolio = lambda **k: called.__setitem__("llm", True) or []
    try:
        nodes.portfolio_node(_base_state(gp_signals=[{"ticker": "X"}]))  # no run_kind -> daily
    finally:
        pa.build_portfolio = orig
    check("portfolio_node_daily_ignores_gp_branch", called["llm"], "LLM sizer used on daily run")


def test_execute_dry_run_places_no_orders():
    _set_live(["gp"])
    get_settings().gp_dry_run = True
    broker = _Broker()
    orig_price = order_builder.get_last_price
    order_builder.get_last_price = lambda t: 10.0
    import connectors.brokers as brokers

    ob = brokers.get_broker
    brokers.get_broker = lambda: broker
    try:
        gp = [
            {"ticker": "AAA", "side": "long", "strategy": "gp", "size_usd": 1000.0, "weight": 0.01}
        ]
        st = _base_state(
            run_kind="gp_rebalance", gp_signals=gp, portfolio_signals=gp, approved=True
        )
        out = nodes.execute_node(st)
    finally:
        order_builder.get_last_price = orig_price
        brokers.get_broker = ob
    ok = out["orders"] == [] and broker.submitted == [] and "DRY-RUN" in out["execution_report"]
    check("execute_dry_run_places_no_orders", ok, f"submitted={len(broker.submitted)}")


def test_execute_live_gp_submits_rebalance_diff():
    _set_live(["gp"])
    get_settings().gp_dry_run = False
    broker = _Broker(positions={"OLD": 10.0})  # a legacy holding -> should be closed
    orig_price = order_builder.get_last_price
    order_builder.get_last_price = lambda t: 10.0
    import connectors.brokers as brokers

    ob = brokers.get_broker
    brokers.get_broker = lambda: broker
    try:
        gp = [
            {"ticker": "AAA", "side": "long", "strategy": "gp", "size_usd": 1000.0, "weight": 0.01}
        ]
        st = _base_state(
            run_kind="gp_rebalance", gp_signals=gp, portfolio_signals=gp, approved=True
        )
        out = nodes.execute_node(st)
    finally:
        order_builder.get_last_price = orig_price
        brokers.get_broker = ob
        get_settings().gp_dry_run = True  # restore default
    tickers = {o["ticker"]: o for o in broker.submitted}
    ok = (
        "AAA" in tickers
        and tickers["AAA"]["side"] == "buy"
        and tickers["AAA"]["qty"] == 100
        and "OLD" in tickers
        and tickers["OLD"]["side"] == "sell"
        and tickers["OLD"]["qty"] == 10
        and out["orders"]
    )
    check("execute_live_gp_submits_rebalance_diff", ok, f"submitted={list(tickers)}")


def test_execute_pead_pairs_path_unchanged_when_selected():
    # Daily pead book: not the GP branch -> signals_to_orders + drop_held + submit.
    _set_live(["pead", "pairs"])
    broker = _Broker()
    orig_price = order_builder.get_last_price
    order_builder.get_last_price = lambda t: 50.0
    import connectors.brokers as brokers

    ob = brokers.get_broker
    brokers.get_broker = lambda: broker
    import agents.compliance_agent as comp

    oc = comp.pre_trade_check
    comp.pre_trade_check = lambda **k: (True, "ok")
    import control.channel as ch

    osr = ch.send_report_sync
    ch.send_report_sync = lambda r: None
    try:
        sigs = [
            {
                "ticker": "NVDA",
                "side": "long",
                "strategy": "pead",
                "size_usd": 5000.0,
                "weight": 0.05,
            }
        ]
        st = _base_state(portfolio_signals=sigs, approved=True)  # daily (no run_kind)
        nodes.execute_node(st)
    finally:
        order_builder.get_last_price = orig_price
        brokers.get_broker = ob
        comp.pre_trade_check = oc
        ch.send_report_sync = osr
    ok = any(o["ticker"] == "NVDA" and o["strategy_tag"] == "pead" for o in broker.submitted)
    ok &= all(o["strategy_tag"] != "gp" for o in broker.submitted)
    check("execute_pead_pairs_path_unchanged_when_selected", ok, f"submitted={broker.submitted}")


if __name__ == "__main__":
    test_portfolio_node_passes_gp_through_on_rebalance()
    test_portfolio_node_daily_ignores_gp_branch()
    test_execute_dry_run_places_no_orders()
    test_execute_live_gp_submits_rebalance_diff()
    test_execute_pead_pairs_path_unchanged_when_selected()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} gp-node checks passed")
    sys.exit(0 if passed == len(results) else 1)
