"""
test_analytics.py — analytics package tests (network-free).

Task 1 coverage: trade journal write/idempotency, FIFO round-trip realized P&L,
open positions. Later tasks append metrics / benchmark / attribution tests.
"""
import os
import sys
import tempfile

from analytics.trade_journal import TradeJournal

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")


def _journal() -> TradeJournal:
    path = os.path.join(tempfile.mkdtemp(), "t.db")
    return TradeJournal(db_path=path)


def _order(ticker, side, qty, strategy_tag="pead"):
    return {"ticker": ticker, "side": side, "qty": qty, "order_type": "market",
            "limit_price": None, "strategy_tag": strategy_tag}


def _fill(price=None, filled=True, order_id="oid"):
    f = {"ticker": "x", "filled": filled, "order_id": order_id, "error": None}
    if price is not None:
        f["fill_price"] = price
    return f


# ── Journal: N writes, then idempotent re-run ─────────────────────────────────
def test_journal_writes_n_and_idempotent():
    j = _journal()
    orders = [_order("GS", "buy", 10), _order("MS", "sell", 5), _order("KO", "buy", 7)]
    first = [j.record(o, _fill(100.0), run_date="2026-06-29", regime="risk_on") for o in orders]
    n_after_first = len(j.all_trades())
    # re-run the exact same node output → deterministic client_order_ids → no dups
    second = [j.record(o, _fill(100.0), run_date="2026-06-29", regime="risk_on") for o in orders]
    n_after_second = len(j.all_trades())
    check("journal_writes_n_and_idempotent",
          all(first) and n_after_first == 3 and not any(second) and n_after_second == 3,
          f"first={first} second={second} rows={n_after_second}")


# ── Round-trip realized P&L: long + short ─────────────────────────────────────
def test_round_trip_realized_pnl():
    j = _journal()
    # long: buy 100 @10 then sell 100 @12 → +200
    j.record(_order("GS", "buy", 100, "pead"), _fill(10.0), run_date="d1")
    j.record(_order("GS", "sell", 100, "pead"), _fill(12.0), run_date="d1")
    # short: sell 50 @20 then buy 50 @18 → +100
    j.record(_order("MS", "sell", 50, "pead"), _fill(20.0), run_date="d1")
    j.record(_order("MS", "buy", 50, "pead"), _fill(18.0), run_date="d1")

    trips = j.closed_round_trips()
    by_ticker = {t["ticker"]: t for t in trips}
    long_ok = abs(by_ticker["GS"]["pnl"] - 200.0) < 1e-9 and by_ticker["GS"]["side"] == "long"
    short_ok = abs(by_ticker["MS"]["pnl"] - 100.0) < 1e-9 and by_ticker["MS"]["side"] == "short"
    native = all(type(t["pnl"]) is float for t in trips)
    check("round_trip_realized_pnl", len(trips) == 2 and long_ok and short_ok and native,
          f"GS={by_ticker['GS']['pnl']} MS={by_ticker['MS']['pnl']}")


# ── Partial close → round-trip on matched qty + open remainder ────────────────
def test_partial_close_and_open_positions():
    j = _journal()
    j.record(_order("KO", "buy", 100, "pead"), _fill(10.0), run_date="d1")
    j.record(_order("KO", "sell", 40, "pead"), _fill(12.0), run_date="d1")

    trips = j.closed_round_trips()
    opens = {(o["ticker"], o["strategy"]): o for o in j.open_positions()}
    trip_ok = len(trips) == 1 and abs(trips[0]["pnl"] - (12 - 10) * 40) < 1e-9 and trips[0]["qty"] == 40
    open_pos = opens.get(("KO", "pead"))
    open_ok = open_pos is not None and abs(open_pos["qty"] - 60.0) < 1e-9 and abs(open_pos["avg_price"] - 10.0) < 1e-9
    check("partial_close_and_open_positions", trip_ok and open_ok,
          f"trip_pnl={trips[0]['pnl'] if trips else None} open={open_pos}")


# ── Pair legs: tag parsed to pair_id; missing price degrades gracefully ───────
def test_pair_id_parse_and_missing_price():
    j = _journal()
    j.record(_order("GS", "buy", 10, "pairs:GS-MS"), _fill(None), run_date="d1")  # no fill price
    rows = j.all_trades()
    row = rows[0]
    # row stored with pair_id parsed, fill_price/notional None, and skipped by round-trips
    ok = (len(rows) == 1 and row["pair_id"] == "GS-MS" and row["fill_price"] is None
          and row["notional"] is None and j.closed_round_trips() == [])
    check("pair_id_parse_and_missing_price", ok, f"row pair_id={row['pair_id']} price={row['fill_price']}")


if __name__ == "__main__":
    test_journal_writes_n_and_idempotent()
    test_round_trip_realized_pnl()
    test_partial_close_and_open_positions()
    test_pair_id_parse_and_missing_price()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} analytics checks passed")
    sys.exit(0 if passed == len(results) else 1)
