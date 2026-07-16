"""control/health.py — structured, on-demand system health check.

Transport-agnostic: `health_check()` returns a native-typed, JSON-safe dict; the Telegram
/health command renders it with `format_health_report()`. NO FABRICATION — an unreachable
component reports status="unavailable" with the error string, never a fake OK.

Components: broker reachability (account equity), Redis/control-store reachability, a cheap
market-data probe, live-loop liveness (heartbeat freshness → detects a wedged loop),
last-pipeline-run freshness (heartbeat), and the kill-switch state. Each probe is isolated
(one failure never hides the others) and every dependency is injectable for testing.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from config.settings import get_settings

log = logging.getLogger(__name__)

_STATUS_EMOJI = {
    "ok": "✅",
    "active": "✅",
    "halted": "🛑",
    "stale": "⚠️",
    "unavailable": "❌",
    "unknown": "❔",
}
# Statuses that make the overall report "degraded" (a deliberate halt does NOT).
_BAD = ("unavailable", "stale")


def _probe_broker(broker) -> dict:
    try:
        equity = broker.get_account_equity()
        return {"status": "ok", "equity_usd": float(equity)}
    except Exception as e:  # noqa: BLE001
        return {"status": "unavailable", "error": str(e)}


def _probe_redis(store) -> dict:
    try:
        store.ping()
        return {"status": "ok"}
    except Exception as e:  # noqa: BLE001
        return {"status": "unavailable", "error": str(e)}


def _probe_market_data(market_data) -> dict:
    try:
        vix = market_data.get_fred_latest("VIXCLS", 0.0)  # cheap, cached
        return {"status": "ok", "vix": float(vix)}
    except Exception as e:  # noqa: BLE001
        return {"status": "unavailable", "error": str(e)}


def _heartbeat_status(store, name: str, now: datetime, max_age_sec: float) -> dict:
    try:
        raw = store.read_heartbeat(name)
    except Exception as e:  # noqa: BLE001 — store unreachable
        return {"status": "unavailable", "error": str(e)}
    if raw is None:
        return {"status": "unknown", "last": None}  # never recorded (not fabricated)
    try:
        last = datetime.fromisoformat(str(raw))
    except (ValueError, TypeError):
        return {"status": "unknown", "last": str(raw)}
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    age = (now - last).total_seconds()
    return {
        "status": "ok" if age <= float(max_age_sec) else "stale",
        "last": str(raw),
        "age_sec": round(float(age), 1),
    }


def _pipeline_max_age_sec(settings) -> float:
    """Cadence-aware pipeline-staleness threshold. The GP quality book rebalances
    MONTHLY (first trading day of the month), so between rebalances the last pipeline
    run is legitimately days/weeks old -- the daily threshold would false-positive as
    "stale". A pead/pairs book runs DAILY and keeps the tight threshold; a MIXED book
    runs daily (pead/pairs drive the cadence) so it uses the daily threshold too. The
    cadence rule mirrors scheduler.todays_run_kind (gp = monthly, pead/pairs = daily);
    an empty/unknown book falls back to the daily threshold (surface staleness sooner)."""
    live = set(settings.live_strategies or [])
    if live & {"pead", "pairs"}:
        return float(settings.health_pipeline_max_age_sec)
    if "gp" in live:
        return float(settings.health_pipeline_max_age_sec_monthly)
    return float(settings.health_pipeline_max_age_sec)


def _probe_switch(switch) -> dict:
    st = switch.get_state()
    if not st.get("available", True):
        return {"status": "unavailable", "error": st.get("error")}
    return {
        "status": "active" if st.get("active", True) else "halted",
        "reason": st.get("reason", ""),
        "changed_at": st.get("changed_at"),
    }


def health_check(
    *,
    broker=None,
    market_data=None,
    store=None,
    switch=None,
    now: Optional[datetime] = None,
) -> dict:
    """Run all probes and return a JSON-safe report. Dependencies default to the shared
    singletons but are injectable for tests. Each probe is isolated: an unreachable
    component reports 'unavailable' (with its error) and the rest still run."""
    s = get_settings()
    now = now or datetime.now(timezone.utc)

    if broker is None:
        from connectors.brokers import get_broker

        broker = get_broker()
    if market_data is None:
        from connectors.market_data import get_market_data_service

        market_data = get_market_data_service()
    if store is None:
        from control.store import get_store

        store = get_store()
    if switch is None:
        from control.switch import get_switch

        switch = get_switch()

    components = {
        "broker": _probe_broker(broker),
        "redis": _probe_redis(store),
        "market_data": _probe_market_data(market_data),
        "live_loop": _heartbeat_status(
            store, "live_risk_loop", now, s.health_live_loop_max_age_sec
        ),
        "pipeline": _heartbeat_status(store, "pipeline", now, _pipeline_max_age_sec(s)),
        "control_switch": _probe_switch(switch),
    }
    overall = "degraded" if any(c["status"] in _BAD for c in components.values()) else "ok"
    return {"overall": overall, "checked_at": now.isoformat(), "components": components}


def format_health_report(report: dict) -> str:
    """Render health_check() output as a readable Telegram message (plain text)."""
    overall = str(report.get("overall", "?")).upper()
    head = "✅" if overall == "OK" else "⚠️"
    lines = [f"{head} System health: {overall}", f"checked {report.get('checked_at', '?')}", ""]
    for name, c in (report.get("components") or {}).items():
        emoji = _STATUS_EMOJI.get(c.get("status"), "❔")
        detail = ""
        if name == "broker" and c.get("status") == "ok":
            detail = f"equity ${c['equity_usd']:,.0f}"
        elif name == "market_data" and c.get("status") == "ok":
            detail = f"VIX {c['vix']:.1f}"
        elif name in ("live_loop", "pipeline"):
            if c.get("status") in ("ok", "stale"):
                detail = f"last {c.get('last')} ({c.get('age_sec')}s ago)"
            elif c.get("status") == "unknown":
                detail = "no tick recorded"
        elif name == "control_switch":
            detail = c.get("reason") or ("active" if c.get("status") == "active" else "")
        if not detail and c.get("error"):
            detail = str(c["error"])[:120]
        lines.append(f"{emoji} {name:<14} {c.get('status'):<12} {detail}".rstrip())
    return "\n".join(lines)
