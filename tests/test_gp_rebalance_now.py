"""test_gp_rebalance_now.py -- on-demand GP rebalance kickoff (network-free).

Asserts: with GP_REBALANCE_NOW set exactly ONE on-demand job is enqueued at startup
(gated on gp being a live strategy); with it unset nothing extra runs; the on-demand
job routes through the SAME scheduled functions (job_morning_pipeline force gp_rebalance
+ job_premarket force) so it inherits the risk/gate/GP_DRY_RUN path; and the flag does
not affect the monthly cadence decision.
"""

import asyncio
import sys
from datetime import date

from apscheduler.triggers.date import DateTrigger

import scheduler
from config.settings import get_settings

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


class _FakeScheduler:
    def __init__(self):
        self.jobs = []

    def add_job(self, func, trigger=None, id=None, replace_existing=False, **kw):
        self.jobs.append({"func": func, "trigger": trigger, "id": id, "replace": replace_existing})


def _with_settings(**kw):
    """Set settings fields; return a restore callable."""
    s = get_settings()
    saved = {k: getattr(s, k) for k in kw}
    for k, v in kw.items():
        setattr(s, k, v)

    def restore():
        for k, v in saved.items():
            setattr(s, k, v)

    return restore


def test_flag_true_enqueues_exactly_one_job():
    restore = _with_settings(gp_rebalance_now=True, live_strategies=["gp"])
    sch = _FakeScheduler()
    try:
        enq = scheduler.maybe_schedule_gp_rebalance_now(sch)
    finally:
        restore()
    ok = (
        enq is True
        and len(sch.jobs) == 1
        and sch.jobs[0]["func"] is scheduler._on_demand_gp_rebalance  # SAME on-demand func
        and sch.jobs[0]["id"] == "gp_rebalance_now"
        and sch.jobs[0]["replace"] is True  # replace_existing -> at most one
        and isinstance(sch.jobs[0]["trigger"], DateTrigger)  # one-shot, not a cron loop
    )
    check("flag_true_enqueues_exactly_one_job", ok, f"jobs={len(sch.jobs)}")


def test_flag_false_enqueues_nothing():
    restore = _with_settings(gp_rebalance_now=False, live_strategies=["gp"])
    sch = _FakeScheduler()
    try:
        enq = scheduler.maybe_schedule_gp_rebalance_now(sch)
    finally:
        restore()
    check("flag_false_enqueues_nothing", enq is False and sch.jobs == [], f"jobs={sch.jobs}")


def test_flag_true_but_gp_not_live_skips():
    restore = _with_settings(gp_rebalance_now=True, live_strategies=["pead", "pairs"])
    sch = _FakeScheduler()
    try:
        enq = scheduler.maybe_schedule_gp_rebalance_now(sch)
    finally:
        restore()
    check("flag_true_but_gp_not_live_skips", enq is False and sch.jobs == [], f"jobs={sch.jobs}")


def test_on_demand_routes_through_scheduled_path():
    calls = {}
    o_morning, o_premarket = scheduler.job_morning_pipeline, scheduler.job_premarket

    async def fake_morning(force_run_kind=None):
        calls["morning"] = force_run_kind

    async def fake_premarket(force=False):
        calls["premarket"] = force

    scheduler.job_morning_pipeline = fake_morning
    scheduler.job_premarket = fake_premarket
    try:
        asyncio.run(scheduler._on_demand_gp_rebalance())
    finally:
        scheduler.job_morning_pipeline = o_morning
        scheduler.job_premarket = o_premarket
    # SAME functions as the scheduled path -> risk gate / human gate / gp_dry_run inherited
    ok = calls.get("morning") == "gp_rebalance" and calls.get("premarket") is True
    check("on_demand_routes_through_scheduled_path", ok, f"calls={calls}")


def test_flag_does_not_affect_cadence():
    # todays_run_kind is independent of gp_rebalance_now (the flag is not an input).
    first_day = date(2026, 8, 3)  # first weekday of Aug 2026
    mid = date(2026, 8, 17)
    for flag in (True, False):
        restore = _with_settings(gp_rebalance_now=flag)
        try:
            ok = scheduler.todays_run_kind(["gp"], first_day) == "gp_rebalance"
            ok &= scheduler.todays_run_kind(["gp"], mid) is None
            ok &= scheduler.todays_run_kind(["pead", "pairs"], mid) == "daily"
        finally:
            restore()
        if not ok:
            break
    check("flag_does_not_affect_cadence", ok, "")


# ── Rolling-drawdown halt gates GP rebalances ─────────────────────────────────
import os as _os  # noqa: E402
import tempfile as _tempfile  # noqa: E402

import risk.rolling_drawdown as rdd  # noqa: E402


class _FakeSnap:
    def __init__(self):
        self.next = ("human_gate_node",)
        self.values = {}


class _FakeGraph:
    def __init__(self):
        self.streamed = False

    async def astream(self, state, config=None):
        self.streamed = True
        yield {"research_node": {}}

    async def aget_state(self, config):
        return _FakeSnap()


class _FakeBroker:
    def get_account_equity(self):
        return 100_000.0


class _RecCh:
    def __init__(self):
        self.msgs = []

    async def notify(self, m):
        self.msgs.append(m)

    async def present_approval(self, *a, **k):
        pass


def _install_sched(halted: bool):
    guard = rdd.RollingDrawdownGuard(path=_os.path.join(_tempfile.mkdtemp(), "s.json"))
    if halted:
        guard.halt("test")
    keys = [
        "is_active",
        "get_broker",
        "GRAPH",
        "get_control_channel",
        "get_rolling_dd_guard",
        "record_heartbeat",
    ]
    saved = {k: getattr(scheduler, k) for k in keys}
    fg, rec = _FakeGraph(), _RecCh()
    scheduler.is_active = lambda: True
    scheduler.get_broker = lambda: _FakeBroker()
    scheduler.GRAPH = fg
    scheduler.get_control_channel = lambda: rec
    scheduler.get_rolling_dd_guard = lambda: guard
    scheduler.record_heartbeat = lambda *a, **k: None

    def restore():
        for k, v in saved.items():
            setattr(scheduler, k, v)

    return fg, rec, restore


def test_gp_rebalance_gated_when_rolling_dd_halted():
    fg, rec, restore = _install_sched(halted=True)
    try:
        asyncio.run(scheduler.job_morning_pipeline(force_run_kind="gp_rebalance"))
    finally:
        restore()
    ok = fg.streamed is False and any("HALTED" in m for m in rec.msgs)  # skipped, alerted
    check(
        "gp_rebalance_gated_when_rolling_dd_halted", ok, f"streamed={fg.streamed} msgs={rec.msgs}"
    )


def test_daily_path_not_gated_by_rolling_dd_halt():
    # even with the rolling halt set, a DAILY (pead/pairs) run is NOT gated -> proceeds.
    fg, rec, restore = _install_sched(halted=True)
    try:
        asyncio.run(scheduler.job_morning_pipeline(force_run_kind="daily"))
    finally:
        restore()
    check("daily_path_not_gated_by_rolling_dd_halt", fg.streamed is True, f"streamed={fg.streamed}")


def test_gp_rebalance_proceeds_when_not_halted():
    fg, rec, restore = _install_sched(halted=False)
    try:
        asyncio.run(scheduler.job_morning_pipeline(force_run_kind="gp_rebalance"))
    finally:
        restore()
    check("gp_rebalance_proceeds_when_not_halted", fg.streamed is True, f"streamed={fg.streamed}")


import control.channel as cc  # noqa: E402
import control.switch as sw  # noqa: E402


class _Ch(cc.BaseControlChannel):
    def __init__(self):
        self.msgs = []
        self.kill_resumed = 0

    async def notify(self, m):
        self.msgs.append(m)

    async def alert(self, m):
        pass

    async def send_report(self, m):
        pass

    async def present_approval(self, *a, **k):
        pass


def _halted_guard():
    guard = rdd.RollingDrawdownGuard(path=_os.path.join(_tempfile.mkdtemp(), "s.json"))
    guard.halt("test")
    return guard


def test_global_resume_does_not_clear_gp_halt():
    # /resume is the GLOBAL kill switch only -- it must NOT silently re-enable a
    # drawdown-halted GP book.
    guard = _halted_guard()
    o_guard = rdd._GUARD
    rdd.set_rolling_dd_guard(guard)
    o_resume = sw.resume
    sw.resume = lambda: None  # stub the Redis-backed kill-switch write
    ch = _Ch()
    try:
        asyncio.run(ch.resume())
    finally:
        sw.resume = o_resume
        rdd.set_rolling_dd_guard(o_guard)
    ok = guard.is_halted() is True  # STILL halted after a global resume
    check("global_resume_does_not_clear_gp_halt", ok, f"halted={guard.is_halted()}")


def test_resume_gp_clears_only_the_dd_halt():
    # /resume_gp clears the rolling-drawdown halt and does NOT touch the kill switch.
    guard = _halted_guard()
    o_guard = rdd._GUARD
    rdd.set_rolling_dd_guard(guard)
    o_resume = sw.resume
    kill_calls = []
    sw.resume = lambda: kill_calls.append(1)
    ch = _Ch()
    try:
        asyncio.run(ch.resume_gp())
    finally:
        sw.resume = o_resume
        rdd.set_rolling_dd_guard(o_guard)
    ok = (
        guard.is_halted() is False  # DD halt cleared
        and kill_calls == []  # kill switch NOT touched
        and any("re-enabled" in m for m in ch.msgs)
    )
    check("resume_gp_clears_only_the_dd_halt", ok, f"halted={guard.is_halted()} kill={kill_calls}")


if __name__ == "__main__":
    test_flag_true_enqueues_exactly_one_job()
    test_flag_false_enqueues_nothing()
    test_flag_true_but_gp_not_live_skips()
    test_on_demand_routes_through_scheduled_path()
    test_flag_does_not_affect_cadence()
    test_gp_rebalance_gated_when_rolling_dd_halted()
    test_daily_path_not_gated_by_rolling_dd_halt()
    test_gp_rebalance_proceeds_when_not_halted()
    test_global_resume_does_not_clear_gp_halt()
    test_resume_gp_clears_only_the_dd_halt()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} gp-rebalance-now checks passed")
    sys.exit(0 if passed == len(results) else 1)
