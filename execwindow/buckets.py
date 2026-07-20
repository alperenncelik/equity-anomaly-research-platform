"""execwindow/buckets.py -- ET time-of-day session buckets (DST-aware).

A Polygon minute bar's `t` is the window-start in ms since the Unix epoch (UTC). We convert to
America/New_York (so DST is handled: 09:30 ET is 13:30 UTC in summer, 14:30 UTC in winter) and map
the minute-of-day to one of the pre-declared regular-session buckets. Bars outside 09:30-16:00 ET
(pre/post-market) map to None and are dropped by callers.
"""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

_ET = ZoneInfo("America/New_York")

# (label, start_minute_inclusive, end_minute_exclusive) in ET minutes-from-midnight. 09:30 == 570.
SESSION_BUCKETS = [
    ("09:30-09:35", 570, 575),
    ("09:35-10:00", 575, 600),
    ("10:00-11:00", 600, 660),
    ("11:00-12:00", 660, 720),
    ("12:00-14:00", 720, 840),
    ("14:00-15:00", 840, 900),
    ("15:00-15:45", 900, 945),
    ("15:45-16:00", 945, 960),
]
BUCKET_LABELS = [b[0] for b in SESSION_BUCKETS]
OPEN_BUCKET = "09:30-09:35"
CLOSE_BUCKET = "15:45-16:00"


def et_datetime(ts_ms) -> datetime:
    """Minute-bar epoch-ms (UTC) -> America/New_York datetime (DST-correct)."""
    return datetime.fromtimestamp(int(ts_ms) / 1000.0, tz=timezone.utc).astimezone(_ET)


def et_date(ts_ms) -> str:
    """ET calendar date (ISO) of a minute bar -- the trading day it belongs to."""
    return et_datetime(ts_ms).date().isoformat()


def bucket_of(ts_ms) -> str | None:
    """The session bucket label for a minute-bar timestamp, or None if outside 09:30-16:00 ET."""
    et = et_datetime(ts_ms)
    minute = et.hour * 60 + et.minute
    for label, lo, hi in SESSION_BUCKETS:
        if lo <= minute < hi:
            return label
    return None
