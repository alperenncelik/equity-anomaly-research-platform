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

import json
import logging
import os
import sqlite3
import threading
import uuid
from collections import deque
from datetime import datetime, timezone

log = logging.getLogger(__name__)

_DEFAULT_DB = os.path.join(os.path.dirname(__file__), "trades.db")

# Bump when the captured feature set changes shape; stored on every observation
# so an offline trainer can filter/migrate by version.
FEATURE_SCHEMA_VERSION = 1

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

-- ML capture (Phase 0): one leak-free observation per OPENED position. Features
-- are snapshotted at decision time and NEVER back-edited; only the outcome
-- columns are filled (once) when the position closes.
CREATE TABLE IF NOT EXISTS ml_observations (
    obs_id                 TEXT PRIMARY KEY,   -- deterministic uuid5(run_date|strategy|ticker)
    run_date               TEXT,
    opened_at              TEXT,               -- UTC ISO timestamp at decision time
    strategy               TEXT,               -- 'pairs' | 'pead'
    ticker                 TEXT,               -- PEAD: symbol; PAIRS: pair_id (e.g. NVDA-AMD)
    pair_id                TEXT,               -- pairs only, else NULL
    side                   TEXT,
    size_usd               REAL,
    regime                 TEXT,
    features               TEXT,               -- JSON: decision-time features (floats or null)
    feature_schema_version INTEGER,
    -- outcome (NULL while open) --
    entry_price            REAL,
    exit_price             REAL,
    realized_pnl           REAL,
    realized_return_pct    REAL,
    holding_days           INTEGER,
    label                  TEXT,               -- 'win' | 'loss' | 'flat'
    exit_reason            TEXT,
    closed_at              TEXT,
    status                 TEXT                -- 'open' | 'closed'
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
        # Execution-mode attribution (step B / step C): which mode submitted this order and WHEN,
        # so the fill-cost harness can attribute realized slippage BY MODE (open vs midday vs close).
        "execution_mode": "TEXT",
        "submission_ts": "TEXT",
    }

    # Lifecycle states from which an order will not change further.
    _TERMINAL = {"filled", "canceled", "cancelled", "expired", "rejected", "done_for_day"}

    # ml_observations columns added after the original Phase-0 schema (ADD COLUMN,
    # backfill NULL). Phase 2 stores the decision-time shadow score here.
    # `excluded_reason` is AUDIT-ONLY provenance for the training-set data-sanity
    # filter (ml.dataset._is_trainable): NULL = trainable; a non-null reason string
    # records why a row would be excluded. The read-time filter is the source of
    # truth — this column never gates training and rows are NEVER deleted.
    _ML_OBS_COLUMNS = {"meta_score": "REAL", "excluded_reason": "TEXT"}

    def _migrate(self) -> None:
        existing = {row["name"] for row in self._conn.execute("PRAGMA table_info(trades)")}
        for col, sqltype in self._EXEC_COLUMNS.items():
            if col not in existing:
                self._conn.execute(f"ALTER TABLE trades ADD COLUMN {col} {sqltype}")
        ml_existing = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(ml_observations)")
        }
        for col, sqltype in self._ML_OBS_COLUMNS.items():
            if col not in ml_existing:
                self._conn.execute(f"ALTER TABLE ml_observations ADD COLUMN {col} {sqltype}")

    # ── Writes ────────────────────────────────────────────────────────────────
    def record(
        self,
        order: dict,
        fill: dict,
        run_date: str | None = None,
        regime: str | None = None,
        execution_mode: str | None = None,
        submission_ts: str | None = None,
    ) -> bool:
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

        order_id = fill.get("order_id") if fill else None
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
                    strategy_tag, pair_id, order_id, client_order_id, status, regime,
                    execution_mode, submission_ts)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    _utc_now(),
                    run_date,
                    ticker,
                    side,
                    qty,
                    fill_price,
                    notional,
                    strategy_tag,
                    pair_id,
                    order_id,
                    coid,
                    status,
                    regime,
                    execution_mode or order.get("execution_mode"),
                    submission_ts,
                ),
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
                (
                    status.get("status"),
                    _f(status.get("filled_qty")),
                    _f(status.get("filled_avg_price")),
                    status.get("filled_at"),
                    _f(status.get("fees")),
                    _utc_now(),
                    client_order_id,
                ),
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
            out.append(
                {
                    "ticker": ticker,
                    "strategy": _strategy_of(tag),
                    "strategy_tag": tag,
                    "qty": _f(net),
                    "avg_price": _f(avg),
                }
            )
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

    # ── ML capture (Phase 0) ────────────────────────────────────────────────────
    def record_observation(self, obs: dict) -> bool:
        """Insert one 'open' observation with its decision-time features. Idempotent
        per (run_date, strategy, ticker) via a deterministic obs_id, so a graph
        resume can't double-insert. Returns True if a new row was written."""
        obs_id = _obs_id(obs["run_date"], obs["strategy"], obs["ticker"])
        with self._lock:
            cur = self._conn.execute(
                """INSERT OR IGNORE INTO ml_observations
                   (obs_id, run_date, opened_at, strategy, ticker, pair_id, side,
                    size_usd, regime, features, feature_schema_version, meta_score, status)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'open')""",
                (
                    obs_id,
                    obs.get("run_date"),
                    obs.get("opened_at"),
                    obs.get("strategy"),
                    obs.get("ticker"),
                    obs.get("pair_id"),
                    obs.get("side"),
                    _f(obs.get("size_usd")),
                    obs.get("regime"),
                    json.dumps(obs.get("features") or {}),
                    FEATURE_SCHEMA_VERSION,
                    _f(obs.get("meta_score")),
                ),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def open_observations(self) -> list[dict]:
        return [o for o in self.export_observations() if o.get("status") == "open"]

    def export_observations(self) -> list[dict]:
        """All observations (features parsed back to a dict) — the offline dataset.
        Order: by opened_at then obs_id for stable downstream processing."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM ml_observations ORDER BY opened_at, obs_id"
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["features"] = json.loads(d["features"]) if d.get("features") else {}
            except (ValueError, TypeError):
                d["features"] = {}
            out.append(d)
        return out

    def update_outcomes(self, broker) -> dict:
        """
        Fill the outcome of 'open' observations whose position has CLOSED, from
        RECONCILED fills (the journaled orders' closed round-trips). For pairs,
        BOTH legs are combined into the single pair observation. Leaves a row
        'open' (outcome NULL) when the instrument is still held or its fills
        aren't reconciled yet — never guesses. Fully idempotent: a closed row is
        never rewritten. Returns {"checked", "closed"}.
        """
        observations = self.export_observations()
        open_obs = [o for o in observations if o.get("status") == "open"]
        if not open_obs:
            return {"checked": 0, "closed": 0}

        try:
            held = {getattr(p, "symbol", None) for p in broker.get_positions()}
        except Exception as e:
            log.warning("[ml] update_outcomes: positions unavailable (%s) — leaving all open", e)
            return {"checked": 0, "closed": 0}

        trips = self.closed_round_trips()
        by_inst: dict[tuple, list[dict]] = {}
        for o in observations:
            by_inst.setdefault((o["strategy"], o["ticker"]), []).append(o)
        for lst in by_inst.values():
            lst.sort(key=lambda o: o.get("opened_at") or "")

        checked = closed = 0
        for o in open_obs:
            checked += 1
            legs, tag = _instrument_legs_tag(o)
            if any(leg in held for leg in legs):
                continue  # still open at the broker → leave open
            lo = o.get("opened_at") or ""
            hi = _next_opened_at(by_inst[(o["strategy"], o["ticker"])], o)
            mine = [
                t
                for t in trips
                if _trip_matches(t, tag, legs) and lo <= (t.get("entry_ts") or "") < hi
            ]
            if not mine:
                continue  # not reconciled yet → leave open (never guess)
            if self._close_observation(o["obs_id"], **_aggregate_outcome(o, mine)):
                closed += 1
        log.info("[ml] update_outcomes: %d checked, %d closed", checked, closed)
        return {"checked": checked, "closed": closed}

    def _close_observation(self, obs_id: str, **outcome) -> bool:
        """Write the outcome and flip status→'closed' ONCE (idempotent: a row that
        is already closed is never rewritten)."""
        with self._lock:
            cur = self._conn.execute(
                """UPDATE ml_observations
                   SET entry_price=?, exit_price=?, realized_pnl=?, realized_return_pct=?,
                       holding_days=?, label=?, exit_reason=?, closed_at=?, status='closed'
                   WHERE obs_id=? AND status='open'""",
                (
                    _f(outcome.get("entry_price")),
                    _f(outcome.get("exit_price")),
                    _f(outcome.get("realized_pnl")),
                    _f(outcome.get("realized_return_pct")),
                    outcome.get("holding_days"),
                    outcome.get("label"),
                    outcome.get("exit_reason"),
                    outcome.get("closed_at"),
                    obs_id,
                ),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def set_excluded_reason(self, obs_id: str, reason: str | None) -> bool:
        """Record AUDIT-ONLY provenance for the training-set sanity filter: write
        `reason` (or NULL to clear) into ml_observations.excluded_reason for one
        row. NON-destructive — never deletes a row, never touches features/outcome,
        and does not gate training (the read-time filter is the source of truth).
        Idempotent; returns True if the row exists."""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE ml_observations SET excluded_reason=? WHERE obs_id=?",
                (reason, obs_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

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


# ── ML capture helpers ──────────────────────────────────────────────────────────


def _obs_id(run_date, strategy, ticker) -> str:
    """Deterministic UUID per (run_date, strategy, ticker) → idempotent inserts."""
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{run_date}|{strategy}|{ticker}"))


def _instrument_legs_tag(o: dict):
    """(leg tickers, strategy_tag) for an observation's underlying instrument."""
    if o["strategy"] == "pairs" and o.get("pair_id"):
        return o["pair_id"].split("-", 1), f"pairs:{o['pair_id']}"
    return [o["ticker"]], "pead"


def _next_opened_at(siblings: list[dict], o: dict) -> str:
    """opened_at of the next observation for the same instrument (window upper
    bound), or a high sentinel — so each observation only claims its own trips."""
    later = [
        s.get("opened_at") or ""
        for s in siblings
        if (s.get("opened_at") or "") > (o.get("opened_at") or "")
    ]
    return min(later) if later else "9999-12-31T23:59:59Z"


def _trip_matches(trip: dict, tag: str, legs: list[str]) -> bool:
    if tag == "pead":
        return trip.get("strategy_tag") == "pead" and trip.get("ticker") in legs
    return trip.get("strategy_tag") == tag  # pairs: both legs share the tag


def _holding_days(entry_ts, exit_ts):
    import numpy as np

    try:
        return int(np.busday_count(str(entry_ts)[:10], str(exit_ts)[:10]))
    except (ValueError, TypeError):
        return None


def _aggregate_outcome(o: dict, trips: list[dict]) -> dict:
    """Combine the matched round-trips (both legs, for a pair) into one outcome."""
    pnl = sum(float(t["pnl"]) for t in trips)
    notional = sum(abs(float(t["entry_price"]) * float(t["qty"])) for t in trips)
    ret = (pnl / notional) if notional else None
    entry_ts = min((t.get("entry_ts") or "") for t in trips)
    exit_ts = max((t.get("exit_ts") or "") for t in trips)
    # Single-leg PEAD exposes prices; a combined pair has no single price.
    if o["strategy"] == "pead":
        entry_price, exit_price = trips[0]["entry_price"], trips[-1]["exit_price"]
    else:
        entry_price = exit_price = None
    label = "win" if pnl > 0 else ("loss" if pnl < 0 else "flat")
    return {
        "entry_price": entry_price,
        "exit_price": exit_price,
        "realized_pnl": pnl,
        "realized_return_pct": ret,
        "holding_days": _holding_days(entry_ts, exit_ts),
        "label": label,
        "exit_reason": None,
        "closed_at": exit_ts or None,
    }


def build_observations(
    portfolio_signals, pairs_signals, pead_signals, macro_regime, run_date, opened_at
) -> list[dict]:
    """
    Pure: map the decision-time graph state into ML observation rows — ONE per
    pair (combining its legs) and one per PEAD ticker. Unavailable features are
    None (never 0). No DB access; deterministic.
    """
    pairs_by_id = {
        f"{s['pair'][0]}-{s['pair'][1]}": s for s in (pairs_signals or []) if s.get("pair")
    }
    pead_by_ticker = {s["ticker"]: s for s in (pead_signals or []) if s.get("ticker")}
    macro = macro_regime or {}
    common = {
        "regime": macro.get("regime"),
        "vix": _f(macro.get("vix")),
        "yield_curve_spread": _f(macro.get("yield_curve_spread")),
        "growth": _f(macro.get("growth")),
        "macro_confidence": _f(macro.get("confidence")),
        "run_date": run_date,
    }
    # Pre-sum pair gross across both legs (dollar-neutral → leg sizes are equal).
    pair_gross: dict = {}
    for s in portfolio_signals or []:
        pid = s.get("pair_id")
        if pid:
            pair_gross[pid] = pair_gross.get(pid, 0.0) + (_f(s.get("size_usd")) or 0.0)

    obs: list[dict] = []
    seen_pairs: set = set()
    for sig in portfolio_signals or []:
        pid = sig.get("pair_id")
        if pid:  # pairs leg → one observation per pair
            if pid in seen_pairs:
                continue
            seen_pairs.add(pid)
            ps = pairs_by_id.get(pid, {})
            features = {
                **common,
                "strategy": "pairs",
                "side": sig.get("side"),
                "size_usd": _f(pair_gross.get(pid)),
                "z_score": _f(ps.get("z_score")),
                "half_life": _f(ps.get("half_life")),
                "hedge_ratio": _f(ps.get("hedge_ratio")),
                "pairs_confidence": _f(ps.get("confidence")),
            }
            obs.append(
                {
                    "strategy": "pairs",
                    "ticker": pid,
                    "pair_id": pid,
                    "side": sig.get("side"),
                    "size_usd": _f(pair_gross.get(pid)),
                    "regime": macro.get("regime"),
                    "run_date": run_date,
                    "opened_at": opened_at,
                    "features": features,
                }
            )
        else:  # pead → one observation per ticker
            tk = sig["ticker"]
            pd = pead_by_ticker.get(tk, {})
            features = {
                **common,
                "strategy": "pead",
                "side": sig.get("side"),
                "size_usd": _f(sig.get("size_usd")),
                "earnings_surprise_pct": _f(pd.get("earnings_surprise_pct")),
                "revenue_surprise_pct": _f(pd.get("revenue_surprise_pct")),  # None preserved
                "sentiment_score": _f(pd.get("sentiment_score")),  # None preserved
                "pead_confidence": _f(pd.get("confidence")),
                "drift_direction": pd.get("drift_direction"),
                "catalyst_date": pd.get("catalyst_date"),
            }
            obs.append(
                {
                    "strategy": "pead",
                    "ticker": tk,
                    "pair_id": None,
                    "side": sig.get("side"),
                    "size_usd": _f(sig.get("size_usd")),
                    "regime": macro.get("regime"),
                    "run_date": run_date,
                    "opened_at": opened_at,
                    "features": features,
                }
            )
    return obs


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
    lots: deque = deque()  # open lots: {qty signed, price, ts}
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
            trips.append(
                {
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
                }
            )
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
