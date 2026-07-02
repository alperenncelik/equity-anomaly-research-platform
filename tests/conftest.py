"""Shared pytest fixtures.

The offline test environment has no Redis, so the real kill switch (control/switch.py)
would fail CLOSED — its correct production behavior when the control plane is unreachable
— and that would make execute_node / the pipeline stand down mid-test. Default the switch
to ACTIVE for every test (a fake Redis with no flag set = active), so unrelated tests see
the current, un-halted behavior. Tests that exercise the kill switch inject their own
halted / failing state per-test (which overrides this for the duration of that test).
"""

from __future__ import annotations

import dotenv
import pytest

import control.switch as _cs

# Hermetic tests: NEVER load the developer's real .env. Some app modules call
# load_dotenv() at import (e.g. `scheduler`), which would inject live broker/API creds
# into os.environ and make "offline" tests hit real services (e.g. the broker returning
# real held positions). Neutralize it here — before any test imports those modules — so
# the suite depends only on injected fakes. (Imported at conftest load, so it applies
# session-wide regardless of test order.)
dotenv.load_dotenv = lambda *a, **k: False


class _ActiveFakeRedis:
    """Dict-backed Redis stand-in with no flag set → is_active() defaults to True."""

    def __init__(self) -> None:
        self._d: dict[str, str] = {}

    def get(self, k):
        return self._d.get(k)

    def set(self, k, v):
        self._d[k] = v
        return True


@pytest.fixture(autouse=True)
def _default_active_kill_switch():
    prev = _cs._SWITCH
    _cs._SWITCH = _cs.KillSwitch(client=_ActiveFakeRedis(), key="test:hedge_fund:control:active")
    try:
        yield
    finally:
        _cs._SWITCH = prev


@pytest.fixture(autouse=True)
def _reset_alerts():
    """Alerts route via a module-global sender + de-dupe memory; reset both after each
    test so an injected fake sender never leaks into another test."""
    yield
    import control.alerts as _al

    _al.set_alert_sender(None)
    _al.reset_alert_dedupe()


@pytest.fixture(autouse=True)
def _reset_control_channel():
    """The control channel is a documented singleton; reset it after each test so an
    injected fake channel never leaks and the next test rebuilds the default."""
    yield
    import control.channel as _ch

    _ch.reset_control_channel()
