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


if __name__ == "__main__":
    test_flag_true_enqueues_exactly_one_job()
    test_flag_false_enqueues_nothing()
    test_flag_true_but_gp_not_live_skips()
    test_on_demand_routes_through_scheduled_path()
    test_flag_does_not_affect_cadence()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} gp-rebalance-now checks passed")
    sys.exit(0 if passed == len(results) else 1)
