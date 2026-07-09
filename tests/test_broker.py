"""
test_broker.py — broker abstraction tests, network-free.

Default resolves to Alpaca; the Alpaca adapter conforms to the Broker Protocol
and delegates to the existing connector (monkeypatchable); the IBKR stub raises
rather than fabricating; unknown brokers fail fast.
"""

import sys

from connectors.brokers import Broker, _make, get_broker, reset_broker
from connectors.brokers.alpaca import AlpacaBroker
from connectors.brokers.ibkr import IBKRBroker

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def test_default_is_alpaca_and_conforms():
    reset_broker()
    b = get_broker()
    ok = b.name == "alpaca" and isinstance(b, Broker) and isinstance(b, AlpacaBroker)
    check("default_is_alpaca_and_conforms", ok, f"broker={b.name}")


def test_alpaca_delegates_to_connector():
    import connectors.alpaca_connector as ac

    calls = {}

    def fake_submit(orders):
        calls["orders"] = orders
        return [{"ticker": "X", "filled": True}]

    orig = ac.submit_orders
    orig_hist = ac.get_portfolio_history
    ac.submit_orders = fake_submit
    ac.get_portfolio_history = lambda: [100.0, 101.0]
    try:
        fills = AlpacaBroker().submit_orders(
            [{"ticker": "X", "side": "buy", "qty": 1, "strategy_tag": "pead"}]
        )
        hist = AlpacaBroker().get_portfolio_history()
    finally:
        ac.submit_orders = orig
        ac.get_portfolio_history = orig_hist
    # both submit_orders and get_portfolio_history delegate to the (monkeypatched)
    # connector module — so behavior tracks the underlying alpaca integration.
    ok = (
        calls.get("orders")
        and fills == [{"ticker": "X", "filled": True}]
        and hist == [100.0, 101.0]
    )
    check("alpaca_delegates_to_connector", ok, f"fills={fills} hist={hist}")


def test_alpaca_map_portfolio_history_native_no_fabrication():
    from types import SimpleNamespace

    from connectors.alpaca_connector import _map_portfolio_history

    # equity series with a None gap and a non-finite point → dropped, rest native
    h = _map_portfolio_history(SimpleNamespace(equity=["100", 101.5, None, float("inf"), 103]))
    ok = h == [100.0, 101.5, 103.0] and all(type(v) is float for v in h)
    # no usable series → None (fall back to journal, never an empty/fake curve)
    ok = ok and _map_portfolio_history(SimpleNamespace(equity=[])) is None
    ok = ok and _map_portfolio_history(SimpleNamespace(equity=None)) is None
    ok = ok and _map_portfolio_history(SimpleNamespace(equity=[None, None])) is None
    check("alpaca_map_portfolio_history_native_no_fabrication", ok, f"h={h}")


def test_ibkr_stub_raises_never_fabricates():
    ib = IBKRBroker()
    conforms = isinstance(ib, Broker)
    raised = 0
    for call in (
        lambda: ib.submit_orders([]),
        ib.get_account_equity,
        ib.get_account_snapshot,
        ib.get_positions,
        ib.cancel_all_orders,
        lambda: ib.close_position("X"),
        ib.liquidate_all,
        ib.get_portfolio_history,
        lambda: ib.get_order_status("coid"),
        lambda: ib.get_asset_shortability(["X"]),
    ):
        try:
            call()
        except NotImplementedError:
            raised += 1
    check("ibkr_stub_raises_never_fabricates", conforms and raised == 10, f"raised={raised}/10")


def test_alpaca_map_asset_shortability_fail_safe():
    from types import SimpleNamespace

    from connectors.alpaca_connector import _map_asset_shortability

    m = _map_asset_shortability(SimpleNamespace(shortable=True, easy_to_borrow=False))
    ok = m == {"shortable": True, "easy_to_borrow": False}
    # missing attributes -> False (fail-safe: never guess 'shortable')
    m2 = _map_asset_shortability(SimpleNamespace())
    ok &= m2 == {"shortable": False, "easy_to_borrow": False}
    # None flag -> False, not truthy
    m3 = _map_asset_shortability(SimpleNamespace(shortable=None, easy_to_borrow=None))
    ok &= m3 == {"shortable": False, "easy_to_borrow": False}
    check("alpaca_map_asset_shortability_fail_safe", ok, f"m={m} m2={m2} m3={m3}")


def test_alpaca_get_asset_shortability_omits_failures():
    # A symbol whose lookup raises is OMITTED (caller treats absent as not-shortable).
    from types import SimpleNamespace

    import connectors.alpaca_connector as ac

    class _FakeClient:
        def get_asset(self, sym):
            if sym == "BAD":
                raise RuntimeError("asset not found")
            return SimpleNamespace(shortable=True, easy_to_borrow=(sym == "AAA"))

    orig = ac._trading
    ac._trading = lambda: _FakeClient()
    try:
        out = ac.get_asset_shortability(["AAA", "BAD", "BBB"])
    finally:
        ac._trading = orig
    ok = set(out) == {"AAA", "BBB"}  # BAD omitted
    ok &= out["AAA"] == {"shortable": True, "easy_to_borrow": True}
    ok &= out["BBB"] == {"shortable": True, "easy_to_borrow": False}
    check("alpaca_get_asset_shortability_omits_failures", ok, f"out={out}")


def test_alpaca_shortability_delegates_to_connector():
    import connectors.alpaca_connector as ac

    orig = ac.get_asset_shortability
    ac.get_asset_shortability = lambda syms: {
        s: {"shortable": True, "easy_to_borrow": False} for s in syms
    }
    try:
        out = AlpacaBroker().get_asset_shortability(["X", "Y"])
    finally:
        ac.get_asset_shortability = orig
    ok = out == {
        "X": {"shortable": True, "easy_to_borrow": False},
        "Y": {"shortable": True, "easy_to_borrow": False},
    }
    check("alpaca_shortability_delegates_to_connector", ok, f"out={out}")


def test_unknown_broker_fails_fast():
    try:
        _make("robinhood")
        ok = False
    except ValueError:
        ok = True
    check("unknown_broker_fails_fast", ok)


def test_get_order_status_in_protocol_and_fake():
    # A fake broker exposing get_order_status conforms to the (extended) Protocol.
    class FakeBroker:
        name = "fake"

        def submit_orders(self, orders):
            return []

        def get_account_equity(self):
            return 0.0

        def get_positions(self):
            return []

        def cancel_all_orders(self):
            return 0

        def close_position(self, symbol):
            return None

        def liquidate_all(self):
            return 0

        def get_portfolio_history(self):
            return None

        def get_account_snapshot(self):
            return {"equity": 0.0, "last_equity": 0.0, "cash": 0.0}

        def get_asset_shortability(self, symbols):
            return {s: {"shortable": True, "easy_to_borrow": False} for s in symbols}

        def get_order_status(self, client_order_id):
            return {
                "status": "filled",
                "filled_qty": 10.0,
                "filled_avg_price": 12.5,
                "filled_at": "2026-06-29T15:00:00",
                "fees": None,
            }

    fb = FakeBroker()
    s = fb.get_order_status("coid-1")
    ok = (
        isinstance(fb, Broker)
        and s["status"] == "filled"
        and s["filled_qty"] == 10.0
        and s["filled_avg_price"] == 12.5
    )
    check("get_order_status_in_protocol_and_fake", ok, f"status={s}")


def test_alpaca_map_account_native_floats():
    from types import SimpleNamespace

    from connectors.alpaca_connector import _map_account

    m = _map_account(SimpleNamespace(equity="105000.5", last_equity="104000", cash="2500"))
    ok = m == {"equity": 105000.5, "last_equity": 104000.0, "cash": 2500.0} and all(
        type(v) is float for v in m.values()
    )
    # missing field → None (not fabricated)
    m2 = _map_account(SimpleNamespace(equity="100"))
    ok = ok and m2["equity"] == 100.0 and m2["last_equity"] is None and m2["cash"] is None
    check("alpaca_map_account_native_floats", ok, f"m={m} m2={m2}")


def test_alpaca_map_order_native_and_no_fabrication():
    from types import SimpleNamespace

    from connectors.alpaca_connector import _map_order

    class Status:  # mimics OrderStatus.FILLED
        value = "filled"

    order = SimpleNamespace(
        status=Status(),
        filled_qty="10",
        filled_avg_price="12.5",
        filled_at=SimpleNamespace(isoformat=lambda: "2026-06-29T15:00:00Z"),
        # no `commission` attribute → fees must be None, not fabricated
    )
    m = _map_order(order)
    ok = (
        m["status"] == "filled"
        and type(m["filled_qty"]) is float
        and m["filled_qty"] == 10.0
        and type(m["filled_avg_price"]) is float
        and m["filled_avg_price"] == 12.5
        and m["filled_at"] == "2026-06-29T15:00:00Z"
        and m["fees"] is None
    )
    # a pending order with no fill → zero qty, None price (not invented)
    pend = _map_order(
        SimpleNamespace(
            status="OrderStatus.NEW", filled_qty="0", filled_avg_price=None, filled_at=None
        )
    )
    ok = (
        ok
        and pend["status"] == "new"
        and pend["filled_qty"] == 0.0
        and pend["filled_avg_price"] is None
    )
    check("alpaca_map_order_native_and_no_fabrication", ok, f"filled={m} pending={pend}")


if __name__ == "__main__":
    test_default_is_alpaca_and_conforms()
    test_alpaca_delegates_to_connector()
    test_alpaca_map_portfolio_history_native_no_fabrication()
    test_ibkr_stub_raises_never_fabricates()
    test_alpaca_map_asset_shortability_fail_safe()
    test_alpaca_get_asset_shortability_omits_failures()
    test_alpaca_shortability_delegates_to_connector()
    test_unknown_broker_fails_fast()
    test_get_order_status_in_protocol_and_fake()
    test_alpaca_map_account_native_floats()
    test_alpaca_map_order_native_and_no_fabrication()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} broker checks passed")
    sys.exit(0 if passed == len(results) else 1)
