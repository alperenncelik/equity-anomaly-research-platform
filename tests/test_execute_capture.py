"""
test_execute_capture.py — ML capture is best-effort inside execute_node.

A failure in observation capture must NEVER block trading: execute_node still
returns its orders/report. Network-free; heavy deps are monkeypatched.
"""

import sys

import agents.compliance_agent as compliance
import analytics.trade_journal as tj
import connectors.brokers as brokers
import connectors.order_builder as order_builder
import connectors.telegram_connector as telegram
from graph import nodes

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


class _FakeBroker:
    def submit_orders(self, orders):
        return [
            {"ticker": o["ticker"], "filled": True, "order_id": "x", "error": None} for o in orders
        ]

    def get_positions(self):
        return []


class _FakeJournal:
    def record(self, *a, **k):
        return True

    def record_observation(self, *a, **k):
        return True


def test_capture_failure_does_not_block_execute_node():
    state = {
        "portfolio_signals": [
            {"ticker": "BB", "side": "long", "strategy": "pead", "size_usd": 1000.0}
        ],
        "pairs_signals": [],
        "pead_signals": [],
        "briefing": "",
        "run_date": "2026-06-30",
        "capital_usd": 100000.0,
        "macro_regime": {"regime": "neutral"},
    }

    saved = {
        "pre": compliance.pre_trade_check,
        "broker": brokers.get_broker,
        "s2o": order_builder.signals_to_orders,
        "drop": order_builder.drop_held_orders,
        "rep": telegram.send_execution_report_sync,
        "journal": tj.get_journal,
        "build": tj.build_observations,
    }
    try:
        compliance.pre_trade_check = lambda **k: (True, "ok")
        brokers.get_broker = lambda: _FakeBroker()
        order_builder.signals_to_orders = lambda sigs: [
            {
                "ticker": "BB",
                "side": "buy",
                "qty": 6,
                "order_type": "market",
                "limit_price": None,
                "strategy_tag": "pead",
            }
        ]
        order_builder.drop_held_orders = lambda orders, broker: orders
        telegram.send_execution_report_sync = lambda r: None
        tj.get_journal = lambda: _FakeJournal()

        def _boom(*a, **k):
            raise RuntimeError("capture exploded")

        tj.build_observations = _boom  # ML capture blows up …

        out = nodes.execute_node(state)  # … execute_node must still succeed
        ok = bool(out.get("orders")) and out["orders"][0]["ticker"] == "BB"
        check("capture_failure_does_not_block_execute_node", ok, f"orders={out.get('orders')}")
    finally:
        compliance.pre_trade_check = saved["pre"]
        brokers.get_broker = saved["broker"]
        order_builder.signals_to_orders = saved["s2o"]
        order_builder.drop_held_orders = saved["drop"]
        telegram.send_execution_report_sync = saved["rep"]
        tj.get_journal = saved["journal"]
        tj.build_observations = saved["build"]


if __name__ == "__main__":
    test_capture_failure_does_not_block_execute_node()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} execute-capture checks passed")
    sys.exit(0 if passed == len(results) else 1)
