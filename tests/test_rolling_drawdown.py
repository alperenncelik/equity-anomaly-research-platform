"""test_rolling_drawdown.py -- persistent rolling high-water-mark drawdown guard."""

import json
import os
import sys
import tempfile

from risk.rolling_drawdown import RollingDrawdownGuard

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _tmp():
    return os.path.join(tempfile.mkdtemp(), "rolling_dd_state.json")


def test_hwm_grows_and_drawdown_is_peak_to_trough():
    g = RollingDrawdownGuard(path=_tmp())
    hwm, dd = g.update(100_000.0)
    ok = hwm == 100_000.0 and dd == 0.0  # fresh high -> 0 dd
    hwm, dd = g.update(110_000.0)  # new high -> hwm rises, dd 0
    ok &= hwm == 110_000.0 and dd == 0.0
    hwm, dd = g.update(88_000.0)  # -20% from the 110k peak
    ok &= hwm == 110_000.0 and abs(dd - 0.20) < 1e-9
    hwm, dd = g.update(99_000.0)  # partial recovery; dd measured vs peak, hwm unchanged
    ok &= hwm == 110_000.0 and abs(dd - 0.10) < 1e-9
    ok &= all(isinstance(x, float) for x in (hwm, dd))  # native floats
    check("hwm_grows_and_drawdown_is_peak_to_trough", ok, f"hwm={hwm} dd={dd}")


def test_hwm_persists_across_restart():
    path = _tmp()
    g1 = RollingDrawdownGuard(path=path)
    g1.update(120_000.0)  # HWM 120k persisted to disk
    # "restart": a brand-new instance reading the same file must see the same HWM,
    # so a drop is measured vs the true peak, not the equity at restart.
    g2 = RollingDrawdownGuard(path=path)
    hwm, dd = g2.update(96_000.0)  # -20% vs the persisted 120k peak
    ok = hwm == 120_000.0 and abs(dd - 0.20) < 1e-9
    ok &= json.load(open(path))["hwm"] == 120_000.0
    check("hwm_persists_across_restart", ok, f"hwm={hwm} dd={dd}")


def test_halt_and_resume_persist():
    path = _tmp()
    g = RollingDrawdownGuard(path=path)
    ok = g.is_halted() is False
    g.halt("rolling drawdown 22%")
    ok &= g.is_halted() is True
    ok &= json.load(open(path))["halted"] is True  # persisted
    # a "restart" still sees the halt (does not silently clear on restart)
    ok &= RollingDrawdownGuard(path=path).is_halted() is True
    g.resume()
    ok &= g.is_halted() is False and RollingDrawdownGuard(path=path).is_halted() is False
    check("halt_and_resume_persist", ok, "")


def test_missing_state_file_defaults_clean():
    g = RollingDrawdownGuard(path=_tmp())  # file does not exist yet
    ok = g.is_halted() is False and g.state()["hwm"] is None
    check("missing_state_file_defaults_clean", ok, "")


if __name__ == "__main__":
    test_hwm_grows_and_drawdown_is_peak_to_trough()
    test_hwm_persists_across_restart()
    test_halt_and_resume_persist()
    test_missing_state_file_defaults_clean()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} rolling-dd checks passed")
    sys.exit(0 if passed == len(results) else 1)
