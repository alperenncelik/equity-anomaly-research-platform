"""control/ — engine control plane.

Transport-agnostic global kill switch: flip one Redis flag from any surface (Telegram,
future UI) to deactivate/re-activate the bot. It only stops NEW automated activity;
open orders and positions are never touched. See control/switch.py.
"""

from control.alerts import notify_alert, set_alert_sender
from control.health import format_health_report, health_check
from control.store import ControlStore, get_store, record_heartbeat
from control.switch import (
    ControlUnavailable,
    KillSwitch,
    get_state,
    get_switch,
    halt,
    is_active,
    resume,
)

__all__ = [
    # kill switch
    "ControlUnavailable",
    "KillSwitch",
    "get_switch",
    "is_active",
    "halt",
    "resume",
    "get_state",
    # control store (heartbeats)
    "ControlStore",
    "get_store",
    "record_heartbeat",
    # alerts + health
    "notify_alert",
    "set_alert_sender",
    "health_check",
    "format_health_report",
]
