"""
connectors/status.py — pure builder for the /status live-snapshot report.

build_status_report(snapshot, positions, starting_capital) -> str renders a
read-only "right now" portfolio snapshot from broker data. Deterministic,
network-free, and None-safe: any missing numeric field is skipped (or shown as
n/a) rather than raising. All rendered numbers are native floats.

Alpaca's unrealized fields are already SIGNED for the position's direction — a
short that falls in price reports a POSITIVE unrealized_pl/plpc — so we render
them as-is and never flip signs.
"""

from __future__ import annotations

from typing import Optional


def _f(x) -> Optional[float]:
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v else None  # drop NaN


def _money(x) -> str:
    v = _f(x)
    return f"${v:,.0f}" if v is not None else "n/a"


def _smoney(x) -> str:
    """Signed dollar amount, e.g. +$5,000 / -$19."""
    v = _f(x)
    if v is None:
        return "n/a"
    return f"{'+' if v >= 0 else '-'}${abs(v):,.0f}"


def _pct(x) -> str:
    v = _f(x)
    return f"{v:+.2%}" if v is not None else "n/a"


def _is_long(position) -> bool:
    side = getattr(position, "side", None)
    if side is not None:
        return str(getattr(side, "value", side)).lower().endswith("long")
    return (_f(getattr(position, "qty", 0)) or 0.0) >= 0


def build_status_report(snapshot: dict, positions: list, starting_capital: float) -> str:
    """Render the live status report. `snapshot` is {equity, last_equity, cash}
    (any may be None); `positions` are broker position objects with signed
    unrealized fields; `starting_capital` is the total-return baseline."""
    snapshot = snapshot or {}
    positions = positions or []
    equity = _f(snapshot.get("equity"))
    last_equity = _f(snapshot.get("last_equity"))
    cash = _f(snapshot.get("cash"))
    start = _f(starting_capital)

    lines = ["📊 Status — live"]

    # ── Header (portfolio) ────────────────────────────────────────────────────
    if equity is not None:
        lines.append(
            f"Equity: {_money(equity)}" + (f"  (cash {_money(cash)})" if cash is not None else "")
        )
        if start and start != 0:
            lines.append(f"Total: {_pct((equity - start) / start)} ({_smoney(equity - start)})")
        if last_equity is not None and last_equity != 0:
            lines.append(
                f"Today: {_pct((equity - last_equity) / last_equity)} ({_smoney(equity - last_equity)})"
            )
    else:
        lines.append("Equity: n/a")

    total_unreal = sum((_f(getattr(p, "unrealized_pl", None)) or 0.0) for p in positions)
    lines.append(f"Open positions: {len(positions)} | Unrealized P&L: {_smoney(total_unreal)}")

    # ── Per position ──────────────────────────────────────────────────────────
    if not positions:
        lines.append("")
        lines.append("No open positions.")
        return "\n".join(lines)

    lines.append("")
    for p in positions:
        arrow = "⬆" if _is_long(p) else "⬇"
        symbol = getattr(p, "symbol", "?")
        mv = _money(getattr(p, "market_value", None))
        since = f"{_pct(getattr(p, 'unrealized_plpc', None))} {_smoney(getattr(p, 'unrealized_pl', None))}"
        today = f"{_pct(getattr(p, 'unrealized_intraday_plpc', None))} {_smoney(getattr(p, 'unrealized_intraday_pl', None))}"
        lines.append(f"{arrow} {symbol}  mv {mv} | since {since} | today {today}")

    return "\n".join(lines)
