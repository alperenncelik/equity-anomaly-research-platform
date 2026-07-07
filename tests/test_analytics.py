"""
test_analytics.py — analytics package tests (network-free).

Task 1 coverage: trade journal write/idempotency, FIFO round-trip realized P&L,
open positions. Later tasks append metrics / benchmark / attribution tests.
"""

import json
import math
import os
import sys
import tempfile

import numpy as np

from analytics import metrics as M
from analytics import performance as P
from analytics.trade_journal import TradeJournal, build_observations

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _journal() -> TradeJournal:
    path = os.path.join(tempfile.mkdtemp(), "t.db")
    return TradeJournal(db_path=path)


def _order(ticker, side, qty, strategy_tag="pead"):
    return {
        "ticker": ticker,
        "side": side,
        "qty": qty,
        "order_type": "market",
        "limit_price": None,
        "strategy_tag": strategy_tag,
    }


def _fill(price=None, filled=True, order_id="oid"):
    f = {"ticker": "x", "filled": filled, "order_id": order_id, "error": None}
    if price is not None:
        f["fill_price"] = price
    return f


def _record_filled(
    j,
    ticker,
    side,
    qty,
    fill_price,
    strategy_tag="pead",
    run_date="d1",
    filled_qty=None,
    status="filled",
    filled_at="t",
):
    """Record an order (intent) then reconcile an actual fill onto it — the real
    flow round-trips now depend on (submitted price is NOT used)."""
    j.record(_order(ticker, side, qty, strategy_tag), _fill(), run_date=run_date)
    coid = j.all_trades()[-1]["client_order_id"]
    j.update_fill(
        coid,
        {
            "status": status,
            "filled_qty": qty if filled_qty is None else filled_qty,
            "filled_avg_price": fill_price,
            "filled_at": filled_at,
            "fees": None,
        },
    )
    return coid


# ── Journal: N writes, then idempotent re-run ─────────────────────────────────
def test_journal_writes_n_and_idempotent():
    j = _journal()
    orders = [_order("GS", "buy", 10), _order("MS", "sell", 5), _order("KO", "buy", 7)]
    first = [j.record(o, _fill(100.0), run_date="2026-06-29", regime="risk_on") for o in orders]
    n_after_first = len(j.all_trades())
    # re-run the exact same node output → deterministic client_order_ids → no dups
    second = [j.record(o, _fill(100.0), run_date="2026-06-29", regime="risk_on") for o in orders]
    n_after_second = len(j.all_trades())
    check(
        "journal_writes_n_and_idempotent",
        all(first) and n_after_first == 3 and not any(second) and n_after_second == 3,
        f"first={first} second={second} rows={n_after_second}",
    )


# ── Round-trip realized P&L: long + short (from real fills) ───────────────────
def test_round_trip_realized_pnl():
    j = _journal()
    # long: buy 100 @10 then sell 100 @12 → +200
    _record_filled(j, "GS", "buy", 100, 10.0)
    _record_filled(j, "GS", "sell", 100, 12.0)
    # short: sell 50 @20 then buy 50 @18 → +100
    _record_filled(j, "MS", "sell", 50, 20.0)
    _record_filled(j, "MS", "buy", 50, 18.0)

    trips = j.closed_round_trips()
    by_ticker = {t["ticker"]: t for t in trips}
    long_ok = abs(by_ticker["GS"]["pnl"] - 200.0) < 1e-9 and by_ticker["GS"]["side"] == "long"
    short_ok = abs(by_ticker["MS"]["pnl"] - 100.0) < 1e-9 and by_ticker["MS"]["side"] == "short"
    native = all(type(t["pnl"]) is float for t in trips)
    check(
        "round_trip_realized_pnl",
        len(trips) == 2 and long_ok and short_ok and native,
        f"GS={by_ticker['GS']['pnl']} MS={by_ticker['MS']['pnl']}",
    )


# ── Partial close → round-trip on matched qty + open remainder ────────────────
def test_partial_close_and_open_positions():
    j = _journal()
    _record_filled(j, "KO", "buy", 100, 10.0)
    _record_filled(j, "KO", "sell", 40, 12.0)

    trips = j.closed_round_trips()
    opens = {(o["ticker"], o["strategy"]): o for o in j.open_positions()}
    trip_ok = (
        len(trips) == 1 and abs(trips[0]["pnl"] - (12 - 10) * 40) < 1e-9 and trips[0]["qty"] == 40
    )
    open_pos = opens.get(("KO", "pead"))
    open_ok = (
        open_pos is not None
        and abs(open_pos["qty"] - 60.0) < 1e-9
        and abs(open_pos["avg_price"] - 10.0) < 1e-9
    )
    check(
        "partial_close_and_open_positions",
        trip_ok and open_ok,
        f"trip_pnl={trips[0]['pnl'] if trips else None} open={open_pos}",
    )


# ── Pair legs: tag parsed to pair_id; missing price degrades gracefully ───────
def test_pair_id_parse_and_missing_price():
    j = _journal()
    j.record(_order("GS", "buy", 10, "pairs:GS-MS"), _fill(None), run_date="d1")
    rows = j.all_trades()
    row = rows[0]
    # row stored with pair_id parsed, fill_price/notional None, and skipped by round-trips
    ok = (
        len(rows) == 1
        and row["pair_id"] == "GS-MS"
        and row["fill_price"] is None
        and row["notional"] is None
        and j.closed_round_trips() == []
    )
    check(
        "pair_id_parse_and_missing_price",
        ok,
        f"row pair_id={row['pair_id']} price={row['fill_price']}",
    )


# ── Metrics: hand-computed values on a fixed series ───────────────────────────
def test_metrics_hand_computed():
    os.environ["ANALYTICS_MIN_OBS"] = "2"  # allow the tiny fixed series
    os.environ["ANALYTICS_RF_ANNUAL"] = "0.0"
    equity = [100.0, 110.0, 99.0]  # returns: +0.10, -0.10
    r = M.daily_return(equity)

    ret_ok = np.allclose(r, [0.10, -0.10])
    # total return = 99/100 - 1
    tr = M.total_return(equity)
    tr_ok = abs(tr - (-0.01)) < 1e-12
    # volatility = std([0.1,-0.1], ddof=1) * sqrt(252) = sqrt(0.02)*sqrt(252)
    vol = M.volatility(r)
    vol_ok = abs(vol - math.sqrt(0.02) * math.sqrt(252)) < 1e-9
    # mean(r)=0 → sharpe=0, sortino=0
    sh_ok = abs(M.sharpe(r) - 0.0) < 1e-12
    so_ok = abs(M.sortino(r) - 0.0) < 1e-12
    # max drawdown: 99/110 - 1 = -0.1 → 0.1
    mdd = M.max_drawdown(equity)
    mdd_ok = abs(mdd - 0.1) < 1e-12
    # calmar = ((1+tr)^(252/2) - 1) / 0.1
    expected_calmar = ((1 + tr) ** (252 / 2) - 1) / 0.1
    cal = M.calmar(r, equity)
    cal_ok = cal is not None and abs(cal - expected_calmar) < 1e-6
    native = all(type(x) is float for x in (tr, vol, mdd, cal))

    check(
        "metrics_hand_computed",
        ret_ok and tr_ok and vol_ok and sh_ok and so_ok and mdd_ok and cal_ok and native,
        f"tr={tr:.4f} vol={vol:.4f} sharpe={M.sharpe(r):.4f} mdd={mdd:.4f} calmar={cal:.4f}",
    )


def test_metrics_sharpe_sign_and_min_obs():
    # positive-drift series WITH real variance → finite, sane, positive sharpe.
    os.environ["ANALYTICS_MIN_OBS"] = "3"
    rets = [0.02, -0.01] * 6  # mean +0.005, genuine dispersion
    equity = [100.0]
    for x in rets:
        equity.append(equity[-1] * (1 + x))
    r = M.daily_return(equity)
    pos = M.sharpe(r)
    # cross-check against the direct formula
    expected = (np.mean(r) - 0.0) / np.std(r, ddof=1) * math.sqrt(252)
    sane = pos is not None and pos > 0 and abs(pos - expected) < 1e-6
    # short history under the default threshold → None
    os.environ["ANALYTICS_MIN_OBS"] = "20"
    none_short = M.sharpe(r)
    check(
        "metrics_sharpe_sign_and_min_obs",
        sane and none_short is None,
        f"sharpe={pos:.3f} (expected {expected:.3f}) short_history={none_short}",
    )


def test_metrics_trade_stats():
    trips = [{"pnl": 200.0}, {"pnl": -50.0}, {"pnl": 100.0}]
    wr = M.win_rate(trips)
    pf = M.profit_factor(trips)
    no_loss = M.profit_factor([{"pnl": 10.0}, {"pnl": 5.0}])  # no losses → None
    empty = M.win_rate([])
    ok = abs(wr - 2 / 3) < 1e-9 and abs(pf - 300 / 50) < 1e-9 and no_loss is None and empty is None
    check("metrics_trade_stats", ok, f"win_rate={wr:.3f} profit_factor={pf} no_loss={no_loss}")


def test_metrics_nan_safe():
    os.environ["ANALYTICS_MIN_OBS"] = "2"
    flat = [100.0, 100.0, 100.0]  # zero dispersion → sharpe/sortino None, vol 0
    r = M.daily_return(flat)
    sh, so, vol = M.sharpe(r), M.sortino(r), M.volatility(r)
    tr_zero = M.total_return([0.0, 100.0])  # zero first equity → None
    os.environ["ANALYTICS_MIN_OBS"] = "20"
    ok = sh is None and so is None and vol == 0.0 and tr_zero is None
    check("metrics_nan_safe", ok, f"sharpe={sh} sortino={so} vol={vol} tr_zero={tr_zero}")


# ── Benchmark comparison: hand-verifiable beta/alpha ──────────────────────────
def test_benchmark_comparison_math():
    os.environ["ANALYTICS_MIN_OBS"] = "5"
    os.environ["ANALYTICS_RF_ANNUAL"] = "0.0"
    rb = np.array([0.01, -0.02, 0.03, -0.01, 0.02, 0.0, 0.015, -0.005])
    r = 2.0 * rb  # perfectly leveraged → beta=2, alpha=0
    bc = P.benchmark_comparison(r, rb)
    expected_ir = float(np.mean(r - rb) / np.std(r - rb, ddof=1) * math.sqrt(252))
    ok = (
        abs(bc["beta"] - 2.0) < 1e-9
        and abs(bc["alpha"] - 0.0) < 1e-9
        and abs(bc["information_ratio"] - expected_ir) < 1e-6
        and all(v is None or type(v) is float for v in bc.values())
    )
    os.environ["ANALYTICS_MIN_OBS"] = "20"
    check(
        "benchmark_comparison_math",
        ok,
        f"beta={bc['beta']:.3f} alpha={bc['alpha']:.2e} ir={bc['information_ratio']:.3f}",
    )


def test_benchmark_short_history_none():
    os.environ["ANALYTICS_MIN_OBS"] = "20"
    bc = P.benchmark_comparison([0.01, -0.01, 0.02], [0.01, 0.0, 0.01])
    check("benchmark_short_history_none", all(v is None for v in bc.values()), f"{bc}")


# ── Attribution sums to total realized P&L ────────────────────────────────────
def test_attribution_sums_to_total():
    j = _journal()
    # pairs: +200 ; pead: -50 (from real fills)
    _record_filled(j, "GS", "buy", 100, 10.0, "pairs:GS-MS")
    _record_filled(j, "GS", "sell", 100, 12.0, "pairs:GS-MS")
    _record_filled(j, "NVDA", "buy", 50, 20.0, "pead")
    _record_filled(j, "NVDA", "sell", 50, 19.0, "pead")

    attr = P.strategy_attribution(j)
    parts = sum(v["realized_pnl"] for v in attr["by_strategy"].values())
    total = attr["total_realized_pnl"]
    shares_ok = (
        abs(attr["by_strategy"]["pairs"]["realized_pnl"] - 200.0) < 1e-9
        and abs(attr["by_strategy"]["pead"]["realized_pnl"] - (-50.0)) < 1e-9
    )
    sums_ok = abs(parts - total) < 1e-9 and abs(total - 150.0) < 1e-9
    check(
        "attribution_sums_to_total",
        shares_ok and sums_ok,
        f"by_strategy={attr['by_strategy']} total={total}",
    )


# ── Equity snapshots persist + curve ordered ──────────────────────────────────
def test_equity_snapshot_and_curve():
    j = _journal()
    for i in range(1, 6):
        j.record_equity(100000 + i * 100, as_of=f"2026-06-{i:02d}")
    j.record_equity(999999, as_of="2026-06-03")  # idempotent overwrite for that day
    curve = j.equity_curve()
    vals = P.get_equity_curve(j)
    ok = (
        len(curve) == 5
        and curve[0]["as_of"] == "2026-06-01"
        and curve[2]["equity"] == 999999.0
        and vals == [c["equity"] for c in curve]
    )
    check("equity_snapshot_and_curve", ok, f"n={len(curve)} day3={curve[2]['equity']}")


# ── Full report: JSON-serializable, headline keys present ──────────────────────
def test_performance_report_json():
    os.environ["ANALYTICS_MIN_OBS"] = "5"
    os.environ["ANALYTICS_RF_ANNUAL"] = "0.0"

    class FakeMD:
        def get_closes(self, ticker, lookback_days=60):
            return [400.0 + 0.3 * i + (i % 3) for i in range(lookback_days)]

    j = _journal()
    for i in range(1, 30):  # 29 snapshots → 28 returns
        j.record_equity(100000 * (1.001**i) + (i % 2) * 50, as_of=f"2026-06-{i:02d}")
    j.record(_order("GS", "buy", 100, "pairs:GS-MS"), _fill(10.0), run_date="d1")
    j.record(_order("GS", "sell", 100, "pairs:GS-MS"), _fill(11.0), run_date="d1")

    report = P.PerformanceReport(journal=j, market_data=FakeMD()).build()
    headline_present = all(k in report for k in P.PerformanceReport.HEADLINE)
    json_ok = True
    try:
        json.dumps(report)  # must be JSON-serializable (no numpy/NaN)
    except (TypeError, ValueError):
        json_ok = False
    types_ok = all(
        report[k] is None or type(report[k]) is float for k in P.PerformanceReport.HEADLINE
    )
    benchmark_ok = report["beta"] is not None  # FakeMD provides enough history
    os.environ["ANALYTICS_MIN_OBS"] = "20"
    check(
        "performance_report_json",
        headline_present and json_ok and types_ok and benchmark_ok,
        f"json_ok={json_ok} beta={report['beta']} sharpe={report['sharpe']}",
    )


# ── Report summary formatting: None-safe + full ───────────────────────────────
def test_format_report_summary():
    # Partial report (everything None) must not raise and shows n/a.
    partial = {
        "benchmark_symbol": "SPY",
        "total_return": None,
        "sharpe": None,
        "max_drawdown": None,
        "sortino": None,
        "beta": None,
        "alpha": None,
        "information_ratio": None,
        "win_rate": None,
        "profit_factor": None,
        "attribution": {"by_strategy": {}},
    }
    s_partial = P.format_report_summary(partial)
    partial_ok = "Performance" in s_partial and "n/a" in s_partial

    full = {
        "benchmark_symbol": "SPY",
        "total_return": 0.123,
        "sharpe": 1.5,
        "max_drawdown": 0.08,
        "sortino": 2.0,
        "beta": 0.9,
        "alpha": 0.02,
        "information_ratio": 0.7,
        "win_rate": 0.6,
        "profit_factor": 1.8,
        "attribution": {
            "by_strategy": {
                "pairs": {"realized_pnl": 1200.0, "share": 0.8},
                "pead": {"realized_pnl": 300.0, "share": 0.2},
            }
        },
    }
    s_full = P.format_report_summary(full)
    full_ok = "12.30%" in s_full and "pairs $1,200" in s_full and "1.50" in s_full
    # also tolerate a totally empty report
    empty_ok = isinstance(P.format_report_summary({}), str) and isinstance(
        P.format_report_summary(None), str
    )
    check(
        "format_report_summary",
        partial_ok and full_ok and empty_ok,
        f"partial_has_na={'n/a' in s_partial} full_has_pct={'12.30%' in s_full}",
    )


# ── Reconciliation (T2) ───────────────────────────────────────────────────────
class FakeBroker:
    """Returns canned statuses per client_order_id; counts lookups."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def get_order_status(self, coid):
        self.calls.append(coid)
        return self.responses.get(
            coid,
            {
                "status": "unknown",
                "filled_qty": 0.0,
                "filled_avg_price": None,
                "filled_at": None,
                "fees": None,
            },
        )


def _coid(j):
    return j.all_trades()[-1]["client_order_id"]


def test_migration_adds_execution_columns():
    import sqlite3

    # Simulate a PRE-EXISTING db lacking execution columns, with one row.
    path = os.path.join(tempfile.mkdtemp(), "old.db")
    con = sqlite3.connect(path)
    con.execute("""CREATE TABLE trades (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT,
                   run_date TEXT, ticker TEXT, side TEXT, qty REAL, fill_price REAL,
                   notional REAL, strategy_tag TEXT, pair_id TEXT, order_id TEXT,
                   client_order_id TEXT NOT NULL UNIQUE, status TEXT, regime TEXT)""")
    con.execute(
        "INSERT INTO trades (ticker, side, qty, client_order_id, status) VALUES "
        "('GS','buy',10,'old-1','accepted')"
    )
    con.commit()
    con.close()

    j = TradeJournal(db_path=path)  # opening runs the migration
    cols = {r["name"] for r in j._conn.execute("PRAGMA table_info(trades)")}
    row = j.all_trades()[0]
    ok = (
        {"filled_qty", "filled_avg_price", "filled_at", "fees", "last_reconciled_at"} <= cols
        and row["client_order_id"] == "old-1"
        and row["filled_qty"] is None
    )  # backfilled NULL
    check("migration_adds_execution_columns", ok, f"new_cols_present={cols >= {'filled_qty'}}")


def test_ml_obs_excluded_reason_column_and_setter():
    import sqlite3

    # A PRE-EXISTING ml_observations table lacking excluded_reason, with one row.
    path = os.path.join(tempfile.mkdtemp(), "oldml.db")
    con = sqlite3.connect(path)
    # Original Phase-0 columns (opened_at present) but WITHOUT meta_score /
    # excluded_reason — the columns the migration must add.
    con.execute(
        "CREATE TABLE ml_observations (obs_id TEXT PRIMARY KEY, opened_at TEXT, "
        "strategy TEXT, ticker TEXT, features TEXT, status TEXT, label TEXT)"
    )
    con.execute(
        "INSERT INTO ml_observations (obs_id, opened_at, strategy) "
        "VALUES ('o1','2026-01-01T00:00:00+00:00','pead')"
    )
    con.commit()
    con.close()

    j = TradeJournal(db_path=path)  # opening runs the additive migration
    cols = {r["name"] for r in j._conn.execute("PRAGMA table_info(ml_observations)")}
    backfilled_null = j.export_observations()[0].get("excluded_reason") is None
    wrote = j.set_excluded_reason("o1", "subfloor_entry_price")
    val = j.export_observations()[0]["excluded_reason"]
    cleared = j.set_excluded_reason("o1", None)
    val_after = j.export_observations()[0]["excluded_reason"]
    missing = j.set_excluded_reason("does-not-exist", "x")
    ok = (
        "excluded_reason" in cols
        and backfilled_null
        and wrote
        and val == "subfloor_entry_price"
        and cleared
        and val_after is None
        and missing is False
    )
    check("ml_obs_excluded_reason_column_and_setter", ok, f"cols_has={('excluded_reason' in cols)}")


def test_reconcile_fill_partial_pending():
    j = _journal()
    j.record(_order("GS", "buy", 100), _fill(), run_date="d1")
    j.record(_order("MS", "sell", 50), _fill(), run_date="d1")
    j.record(_order("KO", "buy", 7), _fill(), run_date="d1")
    coids = [t["client_order_id"] for t in j.all_trades()]
    gs, ms, ko = coids

    broker = FakeBroker(
        {
            gs: {
                "status": "filled",
                "filled_qty": 100.0,
                "filled_avg_price": 11.0,
                "filled_at": "t1",
                "fees": 0.0,
            },
            ms: {
                "status": "partially_filled",
                "filled_qty": 20.0,
                "filled_avg_price": 20.0,
                "filled_at": "t2",
                "fees": None,
            },
            ko: {
                "status": "new",
                "filled_qty": 0.0,
                "filled_avg_price": None,
                "filled_at": None,
                "fees": None,
            },
        }
    )
    res = j.reconcile(broker)
    rows = {t["ticker"]: t for t in j.all_trades()}
    ok = (
        res == {"checked": 3, "updated": 3}
        and rows["GS"]["status"] == "filled"
        and rows["GS"]["filled_avg_price"] == 11.0
        and rows["MS"]["status"] == "partially_filled"
        and rows["MS"]["filled_qty"] == 20.0
        and rows["KO"]["status"] == "new"
        and rows["KO"]["filled_avg_price"] is None
        and all(rows[t]["last_reconciled_at"] for t in ("GS", "MS", "KO"))
    )
    check("reconcile_fill_partial_pending", ok, f"res={res}")


def test_reconcile_idempotent_skips_terminal():
    j = _journal()
    j.record(_order("GS", "buy", 100), _fill(), run_date="d1")
    gs = _coid(j)
    broker = FakeBroker(
        {
            gs: {
                "status": "filled",
                "filled_qty": 100.0,
                "filled_avg_price": 11.0,
                "filled_at": "t1",
                "fees": 0.0,
            }
        }
    )
    j.reconcile(broker)  # → filled (terminal)
    first_calls = len(broker.calls)
    j.reconcile(broker)  # second pass must skip the terminal order
    ok = first_calls == 1 and len(broker.calls) == 1 and j.all_trades()[0]["status"] == "filled"
    check("reconcile_idempotent_skips_terminal", ok, f"calls={broker.calls}")


def test_reconcile_unknown_never_overwrites():
    j = _journal()
    j.record(_order("GS", "buy", 100), _fill(), run_date="d1")
    gs = _coid(j)
    broker = FakeBroker({})  # everything → 'unknown'
    res = j.reconcile(broker)
    row = j.all_trades()[0]
    # intent preserved; no execution data fabricated
    ok = (
        res["updated"] == 0
        and row["status"] == "accepted"
        and row["filled_avg_price"] is None
        and row["filled_qty"] is None
        and gs in broker.calls
    )  # it was queried, but the answer was ignored
    check("reconcile_unknown_never_overwrites", ok, f"status={row['status']} res={res}")


# ── Realized P&L on real fills (T3) ───────────────────────────────────────────
def test_round_trips_use_real_fill_prices_not_intent():
    j = _journal()
    # Submitted (intent) carries no usable price; the actual fills are 10 → 13.
    j.record(
        _order("GS", "buy", 100, "pead"), _fill(price=999.0), run_date="d1"
    )  # bogus submit price
    buy = j.all_trades()[-1]["client_order_id"]
    j.record(_order("GS", "sell", 100, "pead"), _fill(price=999.0), run_date="d1")
    sell = j.all_trades()[-1]["client_order_id"]
    j.update_fill(
        buy,
        {
            "status": "filled",
            "filled_qty": 100.0,
            "filled_avg_price": 10.0,
            "filled_at": "t1",
            "fees": None,
        },
    )
    j.update_fill(
        sell,
        {
            "status": "filled",
            "filled_qty": 100.0,
            "filled_avg_price": 13.0,
            "filled_at": "t2",
            "fees": None,
        },
    )

    trips = j.closed_round_trips()
    # P&L = (13 - 10) * 100 = 300 from FILL prices, not the 999 submit price
    ok = len(trips) == 1 and abs(trips[0]["pnl"] - 300.0) < 1e-9
    check(
        "round_trips_use_real_fill_prices_not_intent",
        ok,
        f"pnl={trips[0]['pnl'] if trips else None} (expected 300 from fills)",
    )


def test_unfilled_orders_excluded_from_pnl():
    j = _journal()
    _record_filled(j, "GS", "buy", 100, 10.0)
    _record_filled(j, "GS", "sell", 100, 12.0)  # filled → one closed round-trip
    # a canceled and a still-pending order on the same name must be ignored
    j.record(_order("GS", "buy", 50, "pead"), _fill(), run_date="d1")
    pend = j.all_trades()[-1]["client_order_id"]
    j.update_fill(
        pend,
        {
            "status": "canceled",
            "filled_qty": 0.0,
            "filled_avg_price": None,
            "filled_at": None,
            "fees": None,
        },
    )
    j.record(_order("GS", "buy", 30, "pead"), _fill(), run_date="d1")  # left pending (no reconcile)

    trips = j.closed_round_trips()
    opens = j.open_positions()
    ok = (
        len(trips) == 1 and abs(trips[0]["pnl"] - 200.0) < 1e-9 and opens == []
    )  # 100/100 fully closed; canceled/pending contribute nothing
    check("unfilled_orders_excluded_from_pnl", ok, f"trips={len(trips)} opens={opens}")


def test_partial_fill_pnl_uses_filled_qty():
    j = _journal()
    _record_filled(j, "KO", "buy", 100, 10.0, status="filled")
    # sell order submitted for 100 but only 40 actually filled (partial)
    j.record(_order("KO", "sell", 100, "pead"), _fill(), run_date="d1")
    sell = j.all_trades()[-1]["client_order_id"]
    j.update_fill(
        sell,
        {
            "status": "partially_filled",
            "filled_qty": 40.0,
            "filled_avg_price": 12.0,
            "filled_at": "t",
            "fees": None,
        },
    )

    trips = j.closed_round_trips()
    opens = {o["ticker"]: o for o in j.open_positions()}
    # realized only on the 40 actually filled; 60 remain open
    ok = (
        len(trips) == 1
        and trips[0]["qty"] == 40.0
        and abs(trips[0]["pnl"] - 80.0) < 1e-9
        and abs(opens["KO"]["qty"] - 60.0) < 1e-9
    )
    check(
        "partial_fill_pnl_uses_filled_qty",
        ok,
        f"trip={trips[0] if trips else None} open={opens.get('KO')}",
    )


def test_metrics_consume_real_fills():
    j = _journal()
    _record_filled(j, "GS", "buy", 100, 10.0)
    _record_filled(j, "GS", "sell", 100, 12.0)  # +200 winner
    _record_filled(j, "MS", "buy", 100, 10.0)
    _record_filled(j, "MS", "sell", 100, 9.0)  # -100 loser
    trips = j.closed_round_trips()
    wr = M.win_rate(trips)
    pf = M.profit_factor(trips)
    ok = abs(wr - 0.5) < 1e-9 and abs(pf - 2.0) < 1e-9  # 200 / |−100|
    check("metrics_consume_real_fills", ok, f"win_rate={wr} profit_factor={pf}")


# ── ML capture: build_observations + record/export (Phase 0) ──────────────────
_PORTFOLIO = [
    {
        "ticker": "NVDA",
        "side": "long",
        "strategy": "pairs",
        "size_usd": 5000.0,
        "pair_id": "NVDA-AMD",
        "leg": "a",
    },
    {
        "ticker": "AMD",
        "side": "short",
        "strategy": "pairs",
        "size_usd": 5000.0,
        "pair_id": "NVDA-AMD",
        "leg": "b",
    },
    {"ticker": "BB", "side": "long", "strategy": "pead", "size_usd": 10000.0},
]
_PAIRS = [
    {
        "pair": ("NVDA", "AMD"),
        "hedge_ratio": 0.36,
        "z_score": -2.31,
        "half_life": 12.0,
        "side": "long",
        "confidence": 0.7,
    }
]
_PEAD = [
    {
        "ticker": "BB",
        "earnings_surprise_pct": 0.142,
        "revenue_surprise_pct": None,
        "sentiment_score": None,
        "drift_direction": "long",
        "confidence": 0.8,
        "catalyst_date": "2026-06-29",
    }
]
_MACRO = {
    "regime": "neutral",
    "vix": 18.2,
    "yield_curve_spread": 0.35,
    "growth": 0.12,
    "confidence": 0.5,
}


def test_build_observations_shape_and_nulls():
    obs = build_observations(
        _PORTFOLIO, _PAIRS, _PEAD, _MACRO, "2026-06-30", "2026-06-30T14:00:00Z"
    )
    by = {o["ticker"]: o for o in obs}
    pair, pead = by.get("NVDA-AMD"), by.get("BB")
    ok = (
        len(obs) == 2  # one per pair, one per ticker
        and pair["strategy"] == "pairs"
        and pair["pair_id"] == "NVDA-AMD"
        and abs(pair["size_usd"] - 10000.0) < 1e-9  # both legs summed
        and pair["features"]["z_score"] == -2.31
        and pair["features"]["hedge_ratio"] == 0.36
        and pair["features"]["vix"] == 18.2
        and pair["features"]["regime"] == "neutral"
        and pead["strategy"] == "pead"
        and pead["pair_id"] is None
        # unavailable PEAD features preserved as None (NOT 0)
        and pead["features"]["revenue_surprise_pct"] is None
        and pead["features"]["sentiment_score"] is None
        and pead["features"]["earnings_surprise_pct"] == 0.142
    )
    check("build_observations_shape_and_nulls", ok, f"obs={[o['ticker'] for o in obs]}")


class _FlatBroker:
    """get_positions() returns the given open symbols (default none)."""

    def __init__(self, open_symbols=()):
        from types import SimpleNamespace

        self._pos = [SimpleNamespace(symbol=s) for s in open_symbols]

    def get_positions(self):
        return list(self._pos)


def test_update_outcomes_pead_closed():
    j = _journal()
    j.record_observation(
        {
            "strategy": "pead",
            "ticker": "BB",
            "pair_id": None,
            "side": "long",
            "size_usd": 1000.0,
            "regime": "neutral",
            "run_date": "2026-06-29",
            "opened_at": "2026-06-29T14:00:00Z",
            "features": {"x": 1.0},
        }
    )
    # opening + closing fills → one closed BB pead round-trip (+$200 on 100 sh @10→12)
    _record_filled(
        j, "BB", "buy", 100, 10.0, "pead", run_date="2026-06-29", filled_at="2026-06-29T15:00:00Z"
    )
    _record_filled(
        j, "BB", "sell", 100, 12.0, "pead", run_date="2026-06-30", filled_at="2026-06-30T15:00:00Z"
    )

    res = j.update_outcomes(_FlatBroker())  # BB no longer held
    row = {o["ticker"]: o for o in j.export_observations()}["BB"]
    ok = (
        res["closed"] == 1
        and row["status"] == "closed"
        and abs(row["realized_pnl"] - 200.0) < 1e-9
        and row["label"] == "win"
        and row["entry_price"] == 10.0
        and row["exit_price"] == 12.0
        and abs(row["realized_return_pct"] - 200.0 / 1000.0) < 1e-9  # pnl / entry notional
        and row["holding_days"] == 1
    )
    check("update_outcomes_pead_closed", ok, f"row={row}")


def test_update_outcomes_pair_combines_legs():
    j = _journal()
    j.record_observation(
        {
            "strategy": "pairs",
            "ticker": "NVDA-AMD",
            "pair_id": "NVDA-AMD",
            "side": "long",
            "size_usd": 2000.0,
            "regime": "neutral",
            "run_date": "2026-06-29",
            "opened_at": "2026-06-29T14:00:00Z",
            "features": {"z_score": -2.0},
        }
    )
    # leg NVDA long +200, leg AMD short +100 → pair realized +300
    _record_filled(
        j,
        "NVDA",
        "buy",
        100,
        10.0,
        "pairs:NVDA-AMD",
        "2026-06-29",
        filled_at="2026-06-29T15:00:00Z",
    )
    _record_filled(
        j,
        "NVDA",
        "sell",
        100,
        12.0,
        "pairs:NVDA-AMD",
        "2026-06-30",
        filled_at="2026-06-30T15:00:00Z",
    )
    _record_filled(
        j,
        "AMD",
        "sell",
        100,
        20.0,
        "pairs:NVDA-AMD",
        "2026-06-29",
        filled_at="2026-06-29T15:00:00Z",
    )
    _record_filled(
        j, "AMD", "buy", 100, 19.0, "pairs:NVDA-AMD", "2026-06-30", filled_at="2026-06-30T15:00:00Z"
    )

    res = j.update_outcomes(_FlatBroker())
    row = {o["ticker"]: o for o in j.export_observations()}["NVDA-AMD"]
    ok = (
        res["closed"] == 1
        and row["status"] == "closed"
        and abs(row["realized_pnl"] - 300.0) < 1e-9
        and row["label"] == "win"
        and row["entry_price"] is None
    )  # combined pair → no single price
    check("update_outcomes_pair_combines_legs", ok, f"row={row}")


def test_update_outcomes_idempotent_and_still_open():
    j = _journal()
    # still-open position: broker still holds BB → row stays open, no outcome
    j.record_observation(
        {
            "strategy": "pead",
            "ticker": "BB",
            "pair_id": None,
            "side": "long",
            "size_usd": 1000.0,
            "regime": "neutral",
            "run_date": "2026-06-29",
            "opened_at": "2026-06-29T14:00:00Z",
            "features": {},
        }
    )
    _record_filled(
        j, "BB", "buy", 100, 10.0, "pead", run_date="2026-06-29", filled_at="2026-06-29T15:00:00Z"
    )
    held = j.update_outcomes(_FlatBroker(open_symbols=["BB"]))
    still_open = {o["ticker"]: o for o in j.export_observations()}["BB"]["status"] == "open"

    # now it closes; first call writes outcome, second call is a no-op
    _record_filled(
        j, "BB", "sell", 100, 9.0, "pead", run_date="2026-06-30", filled_at="2026-06-30T15:00:00Z"
    )
    first = j.update_outcomes(_FlatBroker())
    second = j.update_outcomes(_FlatBroker())
    row = {o["ticker"]: o for o in j.export_observations()}["BB"]
    ok = (
        held["closed"] == 0
        and still_open
        and first["closed"] == 1
        and second["closed"] == 0
        and row["label"] == "loss"
        and abs(row["realized_pnl"] + 100.0) < 1e-9
    )
    check(
        "update_outcomes_idempotent_and_still_open",
        ok,
        f"first={first} second={second} label={row['label']}",
    )


def test_record_observation_idempotent_and_export():
    j = _journal()
    obs = build_observations(
        _PORTFOLIO, _PAIRS, _PEAD, _MACRO, "2026-06-30", "2026-06-30T14:00:00Z"
    )
    first = [j.record_observation(o) for o in obs]
    second = [j.record_observation(o) for o in obs]  # graph resume → no dupes
    rows = j.export_observations()
    by = {r["ticker"]: r for r in rows}
    ok = (
        all(first)
        and not any(second)
        and len(rows) == 2
        and by["BB"]["status"] == "open"
        and by["BB"]["realized_pnl"] is None
        and by["BB"]["features"]["revenue_surprise_pct"] is None  # round-trips as dict + None
        and by["NVDA-AMD"]["feature_schema_version"] == 1
    )
    check(
        "record_observation_idempotent_and_export",
        ok,
        f"first={first} second={second} rows={len(rows)}",
    )


if __name__ == "__main__":
    test_journal_writes_n_and_idempotent()
    test_round_trip_realized_pnl()
    test_partial_close_and_open_positions()
    test_pair_id_parse_and_missing_price()
    test_metrics_hand_computed()
    test_metrics_sharpe_sign_and_min_obs()
    test_metrics_trade_stats()
    test_metrics_nan_safe()
    test_benchmark_comparison_math()
    test_benchmark_short_history_none()
    test_attribution_sums_to_total()
    test_equity_snapshot_and_curve()
    test_performance_report_json()
    test_format_report_summary()
    test_migration_adds_execution_columns()
    test_ml_obs_excluded_reason_column_and_setter()
    test_reconcile_fill_partial_pending()
    test_reconcile_idempotent_skips_terminal()
    test_reconcile_unknown_never_overwrites()
    test_build_observations_shape_and_nulls()
    test_record_observation_idempotent_and_export()
    test_update_outcomes_pead_closed()
    test_update_outcomes_pair_combines_legs()
    test_update_outcomes_idempotent_and_still_open()
    test_round_trips_use_real_fill_prices_not_intent()
    test_unfilled_orders_excluded_from_pnl()
    test_partial_fill_pnl_uses_filled_qty()
    test_metrics_consume_real_fills()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} analytics checks passed")
    sys.exit(0 if passed == len(results) else 1)
