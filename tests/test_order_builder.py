"""
test_order_builder.py — anti-stacking guard, network-free with a fake broker.
"""

import sys
from types import SimpleNamespace

import connectors.order_builder as order_builder
from connectors.order_builder import drop_held_orders, rebalance_orders, signals_to_orders

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


class FakeBroker:
    def __init__(self, symbols, raise_=False):
        self._positions = [SimpleNamespace(symbol=s) for s in symbols]
        self._raise = raise_

    def get_positions(self):
        if self._raise:
            raise RuntimeError("positions unavailable")
        return self._positions


def _order(ticker, tag="pead"):
    return {
        "ticker": ticker,
        "side": "buy",
        "qty": 10,
        "order_type": "market",
        "limit_price": None,
        "strategy_tag": tag,
    }


def test_skips_already_held_ticker():
    orders = [_order("NVDA"), _order("META")]
    kept = drop_held_orders(orders, FakeBroker({"NVDA"}))
    ok = [o["ticker"] for o in kept] == ["META"]
    check("skips_already_held_ticker", ok, f"kept={[o['ticker'] for o in kept]}")


def test_skips_whole_pair_if_either_leg_held():
    # GS held → both GS and MS legs of pairs:GS-MS dropped; unrelated pead kept.
    orders = [_order("GS", "pairs:GS-MS"), _order("MS", "pairs:GS-MS"), _order("KO", "pead")]
    kept = drop_held_orders(orders, FakeBroker({"GS"}))
    ok = [o["ticker"] for o in kept] == ["KO"]
    check("skips_whole_pair_if_either_leg_held", ok, f"kept={[o['ticker'] for o in kept]}")


def test_no_holdings_keeps_all():
    orders = [_order("GS", "pairs:GS-MS"), _order("MS", "pairs:GS-MS"), _order("NVDA")]
    kept = drop_held_orders(orders, FakeBroker(set()))
    check("no_holdings_keeps_all", len(kept) == 3, f"kept={len(kept)}")


def test_fails_open_on_broker_error():
    orders = [_order("GS"), _order("MS")]
    kept = drop_held_orders(orders, FakeBroker(set(), raise_=True))
    # can't determine holdings → submit all rather than silently dropping trades
    check("fails_open_on_broker_error", len(kept) == 2, f"kept={len(kept)}")


# ── Data-sanity price floor (signals_to_orders) ─────────────────────────────────
def _signal(ticker, side="short", size_usd=5000.0):
    return {"ticker": ticker, "side": side, "strategy": "pead", "size_usd": size_usd}


def _with_price(price):
    """Stub order_builder.get_last_price for one call; returns the restore fn."""
    orig = order_builder.get_last_price
    order_builder.get_last_price = lambda t: price
    return orig


def test_bad_data_low_price_produces_no_order():
    # A stale/corrupt sub-$1 print (phantom -100% name) must NOT become an order.
    orig = _with_price(0.03)
    try:
        orders = signals_to_orders([_signal("BB")])
    finally:
        order_builder.get_last_price = orig
    check("bad_data_low_price_produces_no_order", orders == [], f"orders={orders}")


def test_plausible_price_produces_order():
    # Same signal at a normal price still sizes an order (floor doesn't over-reach).
    orig = _with_price(10.0)
    try:
        orders = signals_to_orders([_signal("BB")])
    finally:
        order_builder.get_last_price = orig
    ok = len(orders) == 1 and orders[0]["side"] == "sell" and orders[0]["qty"] == 500
    check("plausible_price_produces_order", ok, f"orders={orders}")


# ── rebalance diff (GP monthly rebalance) ───────────────────────────────────────
class PosBroker:
    """Broker with signed positions {symbol: qty} (short = negative)."""

    def __init__(self, positions: dict, raise_=False):
        self._pos = positions
        self._raise = raise_

    def get_positions(self):
        if self._raise:
            raise RuntimeError("positions unavailable")
        return [SimpleNamespace(symbol=s, qty=str(q)) for s, q in self._pos.items()]


def _tgt(ticker, side, size_usd):
    return {"ticker": ticker, "side": side, "strategy": "gp", "size_usd": size_usd, "weight": 0.0}


def _by_ticker(orders):
    return {o["ticker"]: o for o in orders}


def test_rebalance_open_adjust_and_close():
    orig = _with_price(10.0)  # every name $10
    try:
        # NEW long AAA (target 100sh), NEW short BBB (target -50sh), HELD CCC long 30
        # dropped from target -> close, HELD DDD long 40 target long 60 -> buy 20.
        target = [
            _tgt("AAA", "long", 1000.0),  # 100 sh long
            _tgt("BBB", "short", 500.0),  # 50 sh short
            _tgt("DDD", "long", 600.0),  # 60 sh long (held 40 -> +20)
        ]
        broker = PosBroker({"CCC": 30.0, "DDD": 40.0})
        orders = _by_ticker(rebalance_orders(target, broker))
    finally:
        order_builder.get_last_price = orig
    ok = (
        orders["AAA"]["side"] == "buy"
        and orders["AAA"]["qty"] == 100
        and orders["BBB"]["side"] == "sell"
        and orders["BBB"]["qty"] == 50
        and orders["CCC"]["side"] == "sell"
        and orders["CCC"]["qty"] == 30  # close dropped
        and orders["DDD"]["side"] == "buy"
        and orders["DDD"]["qty"] == 20  # adjust up
        and all(o["strategy_tag"] == "gp" for o in orders.values())
    )
    check("rebalance_open_adjust_and_close", ok, f"orders={orders}")


def test_rebalance_subfloor_target_left_as_is():
    # A target name priced below the floor is NOT sized and, if held, NOT closed.
    orig = _with_price(0.05)  # sub-$1 floor
    try:
        target = [_tgt("PENNY", "long", 1000.0)]
        broker = PosBroker({"PENNY": 25.0})  # already held
        orders = rebalance_orders(target, broker)
    finally:
        order_builder.get_last_price = orig
    check("rebalance_subfloor_target_left_as_is", orders == [], f"orders={orders}")


def test_rebalance_no_change_emits_nothing():
    orig = _with_price(10.0)
    try:
        target = [_tgt("AAA", "long", 1000.0)]  # 100 sh
        broker = PosBroker({"AAA": 100.0})  # already at target
        orders = rebalance_orders(target, broker)
    finally:
        order_builder.get_last_price = orig
    check("rebalance_no_change_emits_nothing", orders == [], f"orders={orders}")


def test_rebalance_fails_safe_on_broker_error():
    orig = _with_price(10.0)
    try:
        orders = rebalance_orders([_tgt("AAA", "long", 1000.0)], PosBroker({}, raise_=True))
    finally:
        order_builder.get_last_price = orig
    check("rebalance_fails_safe_on_broker_error", orders == [], f"orders={orders}")


if __name__ == "__main__":
    test_skips_already_held_ticker()
    test_skips_whole_pair_if_either_leg_held()
    test_no_holdings_keeps_all()
    test_fails_open_on_broker_error()
    test_bad_data_low_price_produces_no_order()
    test_plausible_price_produces_order()
    test_rebalance_open_adjust_and_close()
    test_rebalance_subfloor_target_left_as_is()
    test_rebalance_no_change_emits_nothing()
    test_rebalance_fails_safe_on_broker_error()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} order-builder checks passed")
    sys.exit(0 if passed == len(results) else 1)
