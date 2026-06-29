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
    ac.submit_orders = fake_submit
    try:
        fills = AlpacaBroker().submit_orders([{"ticker": "X", "side": "buy", "qty": 1, "strategy_tag": "pead"}])
    finally:
        ac.submit_orders = orig
    # delegated to the (monkeypatched) connector, and portfolio history is None
    # (→ analytics falls back to journal snapshots rather than fabricating).
    ok = (calls.get("orders") and fills == [{"ticker": "X", "filled": True}]
          and AlpacaBroker().get_portfolio_history() is None)
    check("alpaca_delegates_to_connector", ok, f"fills={fills}")


def test_ibkr_stub_raises_never_fabricates():
    ib = IBKRBroker()
    conforms = isinstance(ib, Broker)
    raised = 0
    for call in (lambda: ib.submit_orders([]), ib.get_account_equity, ib.get_positions,
                 ib.cancel_all_orders, lambda: ib.close_position("X"),
                 ib.liquidate_all, ib.get_portfolio_history):
        try:
            call()
        except NotImplementedError:
            raised += 1
    check("ibkr_stub_raises_never_fabricates", conforms and raised == 7, f"raised={raised}/7")


def test_unknown_broker_fails_fast():
    try:
        _make("robinhood")
        ok = False
    except ValueError:
        ok = True
    check("unknown_broker_fails_fast", ok)


if __name__ == "__main__":
    test_default_is_alpaca_and_conforms()
    test_alpaca_delegates_to_connector()
    test_ibkr_stub_raises_never_fabricates()
    test_unknown_broker_fails_fast()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} broker checks passed")
    sys.exit(0 if passed == len(results) else 1)
