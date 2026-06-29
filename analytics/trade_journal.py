"""
analytics/trade_journal.py

Append-only, queryable record of every submitted order, in SQLite (stdlib).

Design
------
* One row per submitted order, written from execute_node.
* IDEMPOTENT on client_order_id (UNIQUE + INSERT OR IGNORE) so re-running
  execute_node on a graph resume never double-records. When the broker does not
  expose a stable client order id, a DETERMINISTIC one is derived from
  (run_date, strategy_tag, ticker, side, qty) — identical across resumes.
* Thread-safe (one connection guarded by a lock; APScheduler runs jobs in
  worker threads).
* Query helpers: all_trades(), closed_round_trips() (FIFO realized P&L),
  open_positions().

DB path comes from .env ANALYTICS_DB_PATH (default ./analytics/trades.db).
Inject a TradeJournal(db_path=...) for tests; use get_journal() in production.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
from collections import deque
from datetime import datetime, timezone

log = logging.getLogger(__name__)

_DEFAULT_DB = os.path.join(os.path.dirname(__file__), "trades.db")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS trades (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    ts               TEXT NOT NULL,           -- UTC ISO timestamp recorded
    run_date         TEXT,                    -- trading run date (ISO)
    ticker           TEXT NOT NULL,
    side             TEXT NOT NULL,           -- buy | sell
    qty              REAL NOT NULL,
    fill_price       REAL,                    -- nullable (market orders report later)
    notional         REAL,                    -- qty * fill_price, nullable
    strategy_tag     TEXT,                    -- e.g. 'pead' or 'pairs:GS-MS'
    pair_id          TEXT,                    -- 'GS-MS' for pair legs, else NULL
    order_id         TEXT,                    -- broker order id
    client_order_id  TEXT NOT NULL UNIQUE,    -- idempotency key
    status           TEXT,                    -- accepted | filled | rejected
    regime           TEXT
);

CREATE TABLE IF NOT EXISTS equity_snapshots (
    as_of   TEXT PRIMARY KEY,    -- ISO date (one snapshot per day)
    equity  REAL NOT NULL,
    ts      TEXT NOT NULL        -- UTC ISO timestamp recorded
);
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _f(value):
    """Native float or None (never numpy scalar / NaN-as-number)."""
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if v == v else None  # drop NaN


class TradeJournal:
    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path or os.getenv("ANALYTICS_DB_PATH") or _DEFAULT_DB
        if self.db_path != ":memory:":
            parent = os.path.dirname(os.path.abspath(self.db_path))
            os.makedirs(parent, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._migrate()
            self._conn.commit()

    # Execution columns are added by migration (ADD COLUMN, backfill NULL) so
    # both fresh and pre-existing DBs converge. Submission columns are never
    # altered. `status` already exists from submission and is updated in place
    # by reconciliation to reflect the order's live lifecycle state.
    _EXEC_COLUMNS = {
        "filled_qty": "REAL",
        "filled_avg_price": "REAL",
        "filled_at": "TEXT",
        "fees": "REAL",
        "last_reconciled_at": "TEXT",
    }

    # Lifecycle states from which an order will not change further.
    _TERMINAL = {"filled", "canceled", "cancelled", "expired", "rejected", "done_for_day"}

    def _migrate(self) -> None:
        existing = {row["name"] for row in self._conn.execute("PRAGMA table_info(trades)")}
        for col, sqltype in self._EXEC_COLUMNS.items():
            if col not in existing:
                self._conn.execute(f"ALTER TABLE trades ADD COLUMN {col} {sqltype}")

    # ── Writes ────────────────────────────────────────────────────────────────
    def record(self, order: dict, fill: dict, run_date: str | None = None,
               regime: str | None = None) -> bool:
        """
        Record one submitted order. Returns True if a new row was written, False
        if it was a duplicate (idempotent on client_order_id). Never raises on a
        well-formed order; callers should still wrap in try/except defensively.
        """
        ticker = str(order["ticker"])
        side = str(order["side"])
        qty = _f(order.get("qty")) or 0.0
        strategy_tag = order.get("strategy_tag")
        pair_id = order.get("pair_id") or _pair_id_from_tag(strategy_tag)

        fill_price = _f(fill.get("fill_price") if fill else None)
        notional = _f(qty * fill_price) if fill_price is not None else None

        order_id = (fill.get("order_id") if fill else None)
        status = _status(fill)

        coid = (
            (order.get("client_order_id") if order else None)
            or (fill.get("client_order_id") if fill else None)
            or _deterministic_coid(run_date, strategy_tag, ticker, side, qty)
        )

        with self._lock:
            cur = self._conn.execute(
                """INSERT OR IGNORE INTO trades
                   (ts, run_date, ticker, side, qty, fill_price, notional,
                    strategy_tag, pair_id, order_id, client_order_id, status, regime)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (_utc_now(), run_date, ticker, side, qty, fill_price, notional,
                 strategy_tag, pair_id, order_id, coid, status, regime),
            )
            self._conn.commit()
            return cur.rowcount > 0

    # ── Fill reconciliation ─────────────────────────────────────────────────────
    def update_fill(self, client_order_id: str, status: dict) -> bool:
        """Apply a broker status dict to an order's EXECUTION columns only
        (submission columns are never touched). Returns True if a row matched."""
        with self._lock:
            cur = self._conn.execute(
                """UPDATE trades
                   SET status = ?, filled_qty = ?, filled_avg_price = ?,
                       filled_at = ?, fees = ?, last_reconciled_at = ?
                   WHERE client_order_id = ?""",
                (status.get("status"), _f(status.get("filled_qty")),
                 _f(status.get("filled_avg_price")), status.get("filled_at"),
                 _f(status.get("fees")), _utc_now(), client_order_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def reconcile(self, broker) -> dict:
        """
        For every NON-TERMINAL order, ask the broker for its current status and
        update the row. Fully idempotent: terminal orders are skipped, and an
        'unknown'/unavailable response never overwrites a row (no fabrication),
        so calling repeatedly is safe. Returns {"checked", "updated"}.
        """
        checked = updated = 0
        for row in self.all_trades():
            if (row.get("status") or "").lower() in self._TERMINAL:
                continue
            coid = row["client_order_id"]
            try:
                status = broker.get_order_status(coid)
            except Exception as e:
                log.warning("[trade_journal] reconcile: status lookup failed for %s: %s", coid, e)
                continue
            if not status or (status.get("status") or "unknown").lower() == "unknown":
                continue  # don't overwrite intent with a non-answer
            checked += 1
            if self.update_fill(coid, status):
                updated += 1
        log.info("[trade_journal] reconcile: %d checked, %d updated", checked, updated)
        return {"checked": checked, "updated": updated}

    # ── Reads ─────────────────────────────────────────────────────────────────
    def all_trades(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM trades ORDER BY id").fetchall()
        return [dict(r) for r in rows]

    def closed_round_trips(self) -> list[dict]:
        """FIFO-match FILLED orders within each (ticker, strategy_tag) into closed
        round-trips with realized P&L, using actual filled_avg_price / filled_qty.
        Pending/canceled/rejected orders (no fill) are excluded; pairs carry
        pair_id for attribution."""
        trips: list[dict] = []
        for group in self._grouped_filled_trades().values():
            group_trips, _ = _fifo_match(group)
            trips.extend(group_trips)
        return trips

    def open_positions(self) -> list[dict]:
        """Net unmatched FILLED position per (ticker, strategy_tag) after FIFO
        matching: {ticker, strategy, strategy_tag, qty (signed), avg_price}."""
        out: list[dict] = []
        for (ticker, tag), group in self._grouped_filled_trades().items():
            _, lots = _fifo_match(group)
            if not lots:
                continue
            net = sum(l["qty"] for l in lots)
            if abs(net) < 1e-9:
                continue
            avg = sum(l["qty"] * l["price"] for l in lots) / net
            out.append({
                "ticker": ticker, "strategy": _strategy_of(tag), "strategy_tag": tag,
                "qty": _f(net), "avg_price": _f(avg),
            })
        return out

    # ── Equity snapshots (fallback equity-curve source) ───────────────────────
    def record_equity(self, equity, as_of: str | None = None) -> None:
        """Persist a daily account-equity snapshot (idempotent per date —
        re-recording the same day overwrites it)."""
        eq = _f(equity)
        if eq is None:
            return
        day = as_of or datetime.now(timezone.utc).date().isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO equity_snapshots (as_of, equity, ts) VALUES (?,?,?)",
                (day, eq, _utc_now()),
            )
            self._conn.commit()

    def equity_curve(self) -> list[dict]:
        """Daily equity snapshots ordered by date: [{as_of, equity}, ...]."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT as_of, equity FROM equity_snapshots ORDER BY as_of"
            ).fetchall()
        return [{"as_of": r["as_of"], "equity": _f(r["equity"])} for r in rows]

    # ── internals ─────────────────────────────────────────────────────────────
    def _grouped_filled_trades(self) -> dict:
        """Group FILLED order rows by (ticker, strategy_tag), normalized to the
        matcher's shape using ACTUAL fills: qty=filled_qty, fill_price=
        filled_avg_price, ts=filled_at (fallback ts). Unfilled rows are skipped."""
        groups: dict[tuple, list[dict]] = {}
        for row in self.all_trades():
            price = row.get("filled_avg_price")
            qty = row.get("filled_qty") or 0.0
            if price is None or qty <= 0:
                continue  # pending / canceled / rejected — not a real fill
            trade = {
                "id": row["id"],
                "ticker": row["ticker"],
                "side": row["side"],
                "qty": float(qty),
                "fill_price": float(price),
                "strategy_tag": row["strategy_tag"],
                "strategy": _strategy_of(row["strategy_tag"]),
                "ts": row.get("filled_at") or row.get("ts"),
            }
            groups.setdefault((trade["ticker"], trade["strategy_tag"]), []).append(trade)
        return groups

    def close(self) -> None:
        with self._lock:
            self._conn.close()


# ── helpers ─────────────────────────────────────────────────────────────────────

def _pair_id_from_tag(strategy_tag) -> str | None:
    if strategy_tag and ":" in str(strategy_tag):
        return str(strategy_tag).split(":", 1)[1]
    return None


def _strategy_of(strategy_tag) -> str | None:
    if not strategy_tag:
        return None
    return str(strategy_tag).split(":", 1)[0]


def _status(fill) -> str:
    if not fill:
        return "unknown"
    if fill.get("status"):
        return str(fill["status"])
    if fill.get("error"):
        return "rejected"
    return "accepted" if fill.get("filled") else "unknown"


def _deterministic_coid(run_date, strategy_tag, ticker, side, qty) -> str:
    return "|".join([str(run_date or ""), str(strategy_tag or ""), ticker, side, f"{qty:g}"])


def _fifo_match(trades: list[dict]):
    """
    FIFO-match a chronologically ordered list of one instrument's trades into
    closed round-trips. Handles both long-first (buy→sell) and short-first
    (sell→buy). Returns (round_trips, remaining_open_lots).
    """
    trades = sorted(trades, key=lambda t: (t["ts"] or "", t["id"]))
    lots: deque = deque()         # open lots: {qty signed, price, ts}
    trips: list[dict] = []

    for t in trades:
        price = t["fill_price"]
        if price is None:
            continue
        qty = float(t["qty"])
        signed = qty if t["side"] == "buy" else -qty

        # Close against opposite-sign open lots, FIFO.
        while abs(signed) > 1e-12 and lots and (lots[0]["qty"] > 0) != (signed > 0):
            lot = lots[0]
            match = min(abs(signed), abs(lot["qty"]))
            entry_long = lot["qty"] > 0
            pnl = (price - lot["price"]) * match if entry_long else (lot["price"] - price) * match
            trips.append({
                "ticker": t["ticker"],
                "strategy": t.get("strategy") or _strategy_of(t["strategy_tag"]),
                "strategy_tag": t["strategy_tag"],
                "pair_id": _pair_id_from_tag(t["strategy_tag"]),
                "side": "long" if entry_long else "short",
                "qty": float(match),
                "entry_price": float(lot["price"]),
                "exit_price": float(price),
                "pnl": float(pnl),
                "entry_ts": lot["ts"],
                "exit_ts": t["ts"],
            })
            lot["qty"] -= match if lot["qty"] > 0 else -match
            signed -= match if signed > 0 else -match
            if abs(lot["qty"]) < 1e-12:
                lots.popleft()

        if abs(signed) > 1e-12:
            lots.append({"qty": signed, "price": float(price), "ts": t["ts"]})

    return trips, list(lots)


# ── documented singleton ────────────────────────────────────────────────────────
_journal: TradeJournal | None = None
_journal_lock = threading.Lock()


def get_journal() -> TradeJournal:
    """Return the process-wide TradeJournal (built on first use, path from env)."""
    global _journal
    if _journal is None:
        with _journal_lock:
            if _journal is None:
                _journal = TradeJournal()
                log.info("[trade_journal] opened %s", _journal.db_path)
    return _journal
