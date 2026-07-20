"""execution/mode.py -- PURE execution-mode decision logic (no IO, no broker).

Three modes:
  - market_on_open  : TODAY'S BEHAVIOUR + DEFAULT. Pre-market DAY market orders that fill at the
                      09:30 open; submitted on approval (byte-equivalent to before this change).
  - midday_market   : DAY market orders (pure market, NO limit), submitted DURING a configured ET
                      window (default 13:00-15:00 ET) by a scheduled in-session job.
  - market_on_close : Alpaca MOC (time_in_force 'cls'), submitted before the Alpaca cutoff.

Alpaca cutoffs (verified from docs.alpaca.markets/docs/orders-at-alpaca): CLS orders submitted
AFTER 3:50pm ET are rejected -> cutoff 15:50 ET. We fire the deferred MOC job at 15:30 ET for a
20-minute margin. Times are compared in America/New_York wall-clock, so DST is handled.

All logic is pure and returns explicit reasons; the callers FAIL LOUDLY on any refusal (Telegram),
never silently skip or fall back to a more expensive order type.
"""

from __future__ import annotations

from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

MODE_MARKET_ON_OPEN = "market_on_open"
MODE_MIDDAY_MARKET = "midday_market"
MODE_MARKET_ON_CLOSE = "market_on_close"
ALLOWED_MODES = (MODE_MARKET_ON_OPEN, MODE_MIDDAY_MARKET, MODE_MARKET_ON_CLOSE)
DEFERRED_MODES = (MODE_MIDDAY_MARKET, MODE_MARKET_ON_CLOSE)

# window_status values
OPEN = "open"
BEFORE = "before"
AFTER = "after"


def resolve_execution_mode(value) -> str:
    """Normalize + VALIDATE. Raises ValueError on an unknown mode (fail loud at config resolution
    rather than silently defaulting to an expensive order type)."""
    m = str(value).strip().lower()
    if m not in ALLOWED_MODES:
        raise ValueError(f"invalid execution_mode {value!r}; allowed: {', '.join(ALLOWED_MODES)}")
    return m


def is_deferred(mode) -> bool:
    """True for modes whose submission is deferred to an in-session scheduled job."""
    return resolve_execution_mode(mode) in DEFERRED_MODES


def order_time_in_force(mode) -> str:
    """Alpaca time_in_force for a mode. market_on_close -> 'cls'; open/midday -> 'day' (pure market,
    NO limit orders in this change)."""
    return "cls" if resolve_execution_mode(mode) == MODE_MARKET_ON_CLOSE else "day"


def _hhmm(s) -> time:
    h, m = str(s).split(":")
    return time(int(h), int(m))


def to_et(dt: datetime) -> datetime:
    """Any tz-aware datetime (or naive treated as UTC) -> America/New_York (DST-correct)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(ET)


def et_date(dt: datetime) -> str:
    return to_et(dt).date().isoformat()


def deferred_fire_time_et(mode, settings) -> str:
    """The ET clock time at which the in-session submission job fires for a deferred mode
    ('' for market_on_open, which submits on approval)."""
    mode = resolve_execution_mode(mode)
    if mode == MODE_MIDDAY_MARKET:
        return settings.execution_midday_start_et
    if mode == MODE_MARKET_ON_CLOSE:
        return settings.execution_moc_submit_et
    return ""


def window_status(mode, now: datetime, settings) -> str:
    """Where `now` (ET wall-clock) sits relative to the mode's submission window:
    OPEN (submittable), BEFORE (window not open yet), AFTER (window/cutoff passed).
    market_on_open is always OPEN (submitted on approval). MOC has no early bound -- OPEN until the
    15:50 cutoff, then AFTER."""
    mode = resolve_execution_mode(mode)
    if mode == MODE_MARKET_ON_OPEN:
        return OPEN
    hm = to_et(now).time()
    if mode == MODE_MIDDAY_MARKET:
        start, end = _hhmm(settings.execution_midday_start_et), _hhmm(settings.execution_midday_end_et)
        if hm < start:
            return BEFORE
        if hm < end:
            return OPEN
        return AFTER
    # market_on_close: submittable any time before the Alpaca cutoff
    if hm < _hhmm(settings.execution_moc_cutoff_et):
        return OPEN
    return AFTER


def submission_allowed(mode, now: datetime, settings) -> tuple[bool, str]:
    """(allowed, reason). Allowed iff the mode's submission window is OPEN at `now`."""
    status = window_status(mode, now, settings)
    if status == OPEN:
        return True, f"{mode}: within submission window"
    if status == BEFORE:
        return False, f"{mode}: before submission window (opens {deferred_fire_time_et(mode, settings)} ET)"
    if mode == MODE_MARKET_ON_CLOSE:
        return False, f"{mode}: PAST Alpaca MOC cutoff {settings.execution_moc_cutoff_et} ET (cls rejected after 15:50 ET)"
    return False, f"{mode}: after submission window (closed {settings.execution_midday_end_et} ET)"


def _fire_time_reached(mode, now: datetime, settings) -> bool:
    fire = deferred_fire_time_et(mode, settings)
    return bool(fire) and to_et(now).time() >= _hhmm(fire)


# ── decision surfaces for the two callers ────────────────────────────────────
# approval-callback actions
CB_SUBMIT_NOW = "submit_now"
CB_DEFER = "defer_to_job"
CB_FAIL_LATE = "fail_too_late"


def approval_callback_action(mode, now: datetime, settings) -> tuple[str, str]:
    """What the Telegram approval handler should do once the operator approves.
    market_on_open -> submit now (byte-equivalent). Deferred modes: submit now only if we are at/
    after the job fire time AND still in-window (operator approved late-but-valid); defer to the
    scheduled job if before the fire time; fail loud if the window/cutoff has passed."""
    mode = resolve_execution_mode(mode)
    if mode == MODE_MARKET_ON_OPEN:
        return CB_SUBMIT_NOW, "market_on_open: submit on approval"
    status = window_status(mode, now, settings)
    if status == AFTER:
        return CB_FAIL_LATE, submission_allowed(mode, now, settings)[1]
    if status == OPEN and _fire_time_reached(mode, now, settings):
        return CB_SUBMIT_NOW, f"{mode}: approved within the submission window -- submitting now"
    return CB_DEFER, f"{mode}: approved; the scheduled job will submit at {deferred_fire_time_et(mode, settings)} ET"


# deferred-job / startup-reconciliation actions
JOB_SUBMIT = "submit"
JOB_NOOP_NOT_DEFERRED = "noop_not_deferred"
JOB_NOOP_DONE = "noop_already_done"
JOB_NOOP_EARLY = "noop_before_window"
JOB_FAIL_STALE = "fail_stale_thread"
JOB_FAIL_NOT_APPROVED = "fail_not_approved"
JOB_FAIL_HALTED = "fail_halted"
JOB_FAIL_LATE = "fail_window_passed"


def deferred_job_action(
    mode,
    now: datetime,
    settings,
    *,
    has_pending: bool,
    run_date: str | None,
    approved: bool | None,
    approved_at: str | None,
    halted: bool,
    dd_halted: bool,
) -> tuple[str, str]:
    """Decide what the in-session submission job (or startup reconciliation) should do for TODAY's
    thread. Pure. `has_pending` = the graph is paused at the human gate (not yet submitted);
    `run_date`/`approved_at` are validated against today's ET date so a STALE thread is refused.
    BEFORE the window it is a quiet no-op (the scheduled job hasn't fired yet -- important because
    startup reconciliation can run at any time); AFTER the window it is a loud miss."""
    mode = resolve_execution_mode(mode)
    if mode not in DEFERRED_MODES:
        return JOB_NOOP_NOT_DEFERRED, "mode is not deferred"
    if not has_pending:
        return JOB_NOOP_DONE, "no pending submission (already executed or nothing to do)"
    today = et_date(now)
    # Refuse a stale thread: the run must belong to TODAY (ET).
    if str(run_date) != today:
        return JOB_FAIL_STALE, f"run_date {run_date!r} is not today ({today}) -- refusing stale thread"
    status = window_status(mode, now, settings)
    if status == BEFORE:
        return JOB_NOOP_EARLY, f"before the submission window (opens {deferred_fire_time_et(mode, settings)} ET)"
    if approved is False:
        return JOB_NOOP_DONE, "operator declined (approved=False)"
    if approved is not True:
        return JOB_FAIL_NOT_APPROVED, "not approved by the submission time"
    if approved_at is not None and et_date(_parse_iso(approved_at)) != today:
        return JOB_FAIL_STALE, f"approved_at {approved_at!r} is not today ({today}) -- refusing stale approval"
    if status == AFTER:
        return JOB_FAIL_LATE, submission_allowed(mode, now, settings)[1]
    if halted or dd_halted:
        return JOB_FAIL_HALTED, "kill switch / rolling-drawdown halt active"
    return JOB_SUBMIT, f"{mode}: submitting today's approved rebalance"


def _parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
