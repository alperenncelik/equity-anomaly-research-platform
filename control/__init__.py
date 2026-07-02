"""control/ — engine control plane.

Transport-agnostic global kill switch: flip one Redis flag from any surface (Telegram,
future UI) to deactivate/re-activate the bot. It only stops NEW automated activity;
open orders and positions are never touched. See control/switch.py.
"""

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
    "ControlUnavailable",
    "KillSwitch",
    "get_switch",
    "is_active",
    "halt",
    "resume",
    "get_state",
]
