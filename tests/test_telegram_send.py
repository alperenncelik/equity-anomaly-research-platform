"""test_telegram_send.py — outbound Telegram send is event-loop safe (network-free).

Regression for 'Unknown error in HTTP implementation: RuntimeError(Event loop is
closed)': a module-level Bot singleton binds its httpx client to the first loop that
drives it, so a later send from a different (closed) loop raised. _send_new now builds
a FRESH Bot per send and uses it via `async with`, so the client lives and dies on the
current loop. Uses a fake Bot that mimics httpx loop-binding; no network, no token.
"""

import asyncio
import sys

import connectors.telegram_connector as tc

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


class LoopBoundFakeBot:
    """Mimics a python-telegram-bot Bot whose httpx client is bound at `async with`
    entry: a send on any loop other than the one it was entered on (or after that loop
    closed) raises 'Event loop is closed', exactly like the real bug."""

    def __init__(self):
        self.entered_loop = None
        self.sent = []

    async def __aenter__(self):
        # Bind the "client" to a loop ONCE (like httpx creating its client on first
        # use) and never re-bind — so a reused bot keeps its original (possibly closed)
        # loop, exactly as the real singleton did.
        if self.entered_loop is None:
            self.entered_loop = asyncio.get_running_loop()
        return self

    async def __aexit__(self, *exc):
        return False

    async def send_message(self, **kwargs):
        loop = asyncio.get_running_loop()
        if (
            self.entered_loop is None
            or self.entered_loop is not loop
            or self.entered_loop.is_closed()
        ):
            raise RuntimeError("Event loop is closed")
        self.sent.append(kwargs.get("text"))


def _install_factory(made: list):
    """Point _new_bot at a counting factory returning a fresh fake per call."""
    orig = tc._new_bot

    def factory():
        bot = LoopBoundFakeBot()
        made.append(bot)
        return bot

    tc._new_bot = factory
    return orig


def test_fresh_bot_per_send_survives_multiple_closed_loops():
    # Three sends, each on its OWN throwaway asyncio.run() loop (like the _run_coro
    # sync-bridge path). A fresh Bot per send means none is reused across a closed loop.
    made: list = []
    orig = _install_factory(made)
    try:
        for i in range(3):
            asyncio.run(tc._send_new(f"msg{i}"))  # must NOT raise 'Event loop is closed'
    finally:
        tc._new_bot = orig
    ok = (
        len(made) == 3  # a fresh Bot per send (not a reused singleton)
        and all(b.sent == [f"msg{i}"] for i, b in enumerate(made))
        and all(b.entered_loop.is_closed() for b in made)  # each lived on its own now-closed loop
    )
    check("fresh_bot_per_send_survives_multiple_closed_loops", ok, f"n_bots={len(made)}")


def test_singleton_reuse_would_fail_across_loops():
    # Documents the bug the fix prevents: ONE bot reused across two loops -> the second
    # send (on a different/closed loop) raises 'Event loop is closed'.
    shared = LoopBoundFakeBot()
    tc_orig = tc._new_bot
    tc._new_bot = lambda: shared  # simulate the old module-level singleton
    raised = ""
    try:
        asyncio.run(tc._send_new("first"))  # binds `shared` to loop #1 (then closed)
        try:
            asyncio.run(tc._send_new("second"))  # loop #2 -> stale client
        except RuntimeError as e:
            raised = str(e)
    finally:
        tc._new_bot = tc_orig
    check(
        "singleton_reuse_would_fail_across_loops",
        "Event loop is closed" in raised,
        f"raised={raised!r}",
    )


def test_no_token_logs_and_returns(monkeypatch=None):
    # With no configured bot (_new_bot -> None), _send_new logs and returns (no send).
    orig = tc._new_bot
    tc._new_bot = lambda: None
    try:
        asyncio.run(tc._send_new("nowhere"))  # must not raise
    finally:
        tc._new_bot = orig
    check("no_token_logs_and_returns", True, "no exception")


if __name__ == "__main__":
    test_fresh_bot_per_send_survives_multiple_closed_loops()
    test_singleton_reuse_would_fail_across_loops()
    test_no_token_logs_and_returns()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} telegram-send checks passed")
    sys.exit(0 if passed == len(results) else 1)
