"""
test_order_builder.py — anti-stacking guard, network-free with a fake broker.
"""

import sys
from types import SimpleNamespace

import connectors.order_builder as order_builder
from connectors.order_builder import drop_held_orders, signals_to_orders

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


if __name__ == "__main__":
    test_skips_already_held_ticker()
    test_skips_whole_pair_if_either_leg_held()
    test_no_holdings_keeps_all()
    test_fails_open_on_broker_error()
    test_bad_data_low_price_produces_no_order()
    test_plausible_price_produces_order()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} order-builder checks passed")
    sys.exit(0 if passed == len(results) else 1)
