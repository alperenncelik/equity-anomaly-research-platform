"""
test_pairs_rules.py — the SHARED pure pairs risk-overlay decision (network-free).

This helper is the single source of truth that both the live exits
(risk/position_manager) and the offline backtest (backtest/engine) call, so the
two can never drift. Tests cover entry gating, exit priority, None-handling, and
that both call sites import the very same function object.
"""

import sys

from risk.pairs_rules import pairs_entry_allowed, pairs_exit_reason

results: list[tuple[str, bool]] = []

# Canonical bands used throughout.
Z_EXIT, Z_STOP, COINT_T, MAX_HOLD = 0.5, 3.5, 0.05, 60


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _exit(z, coint_p, hold_days):
    return pairs_exit_reason(
        z=z,
        coint_p=coint_p,
        hold_days=hold_days,
        z_exit=Z_EXIT,
        z_stop=Z_STOP,
        coint_threshold=COINT_T,
        max_hold=MAX_HOLD,
    )


def test_entry_band():
    ok = (
        pairs_entry_allowed(2.0, 2.0, 3.5)  # at entry threshold → allowed
        and pairs_entry_allowed(-3.0, 2.0, 3.5)  # sign-agnostic
        and not pairs_entry_allowed(1.5, 2.0, 3.5)  # below entry → no
        and not pairs_entry_allowed(3.5, 2.0, 3.5)  # at/over stop → blown out, skip
        and not pairs_entry_allowed(7.7, 2.0, 3.5)
        and not pairs_entry_allowed(None, 2.0, 3.5)  # unknown z → no entry
    )
    check("entry_band", ok)


def test_exit_priority_and_branches():
    ok = (
        _exit(4.0, 0.01, 5) == "stop_loss"  # |z| >= z_stop
        and _exit(-3.6, 0.01, 5) == "stop_loss"  # sign-agnostic
        and _exit(2.0, 0.9, 5) == "cointegration_break"  # coint broke (z in band)
        and _exit(0.3, 0.01, 5) == "mean_reversion"  # reverted, still cointegrated
        and _exit(2.0, 0.01, MAX_HOLD) == "max_hold"  # in band, held too long
        and _exit(2.0, 0.01, 5) is None  # in band, cointegrated, young → hold
        # stop_loss / cointegration_break are checked BEFORE max_hold:
        and _exit(4.0, 0.9, MAX_HOLD) == "stop_loss"
        and _exit(2.0, 0.9, MAX_HOLD) == "cointegration_break"
    )
    check("exit_priority_and_branches", ok)


def test_missing_data_never_forces_exit():
    ok = (
        _exit(None, None, 5) is None  # nothing known → hold
        and _exit(None, 0.01, 5) is None  # z unknown, coint fine → hold
        and _exit(2.0, None, 5) is None  # in band, coint UNKNOWN → NOT a break
        and _exit(None, None, None) is None
    )
    # a None coint_p must not be read as "p > threshold"
    ok = ok and _exit(2.0, None, MAX_HOLD) == "max_hold"  # only the known rule fires
    check("missing_data_never_forces_exit", ok)


def test_live_and_backtest_share_one_helper():
    # Both call sites must reference the SAME function object (can't drift).
    import backtest.engine as engine
    import risk.position_manager as pm

    same = (
        engine.pairs_exit_reason is pairs_exit_reason and pm.pairs_exit_reason is pairs_exit_reason
    )
    # And they produce identical decisions for identical inputs (definitionally,
    # since it's one function) — verify across a battery of cases.
    cases = [
        (4.0, 0.01, 5),
        (2.0, 0.9, 5),
        (0.3, 0.01, 5),
        (2.0, 0.01, MAX_HOLD),
        (None, None, 5),
        (2.0, None, 5),
    ]
    agree = all(
        engine.pairs_exit_reason(
            z=z,
            coint_p=p,
            hold_days=h,
            z_exit=Z_EXIT,
            z_stop=Z_STOP,
            coint_threshold=COINT_T,
            max_hold=MAX_HOLD,
        )
        == pm.pairs_exit_reason(
            z=z,
            coint_p=p,
            hold_days=h,
            z_exit=Z_EXIT,
            z_stop=Z_STOP,
            coint_threshold=COINT_T,
            max_hold=MAX_HOLD,
        )
        for (z, p, h) in cases
    )
    check("live_and_backtest_share_one_helper", same and agree, f"same={same} agree={agree}")


if __name__ == "__main__":
    test_entry_band()
    test_exit_priority_and_branches()
    test_missing_data_never_forces_exit()
    test_live_and_backtest_share_one_helper()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} pairs-rules checks passed")
    sys.exit(0 if passed == len(results) else 1)
