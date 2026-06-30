"""
test_status_report.py — /status live-snapshot builder, network-free with fakes.
"""

import sys
from types import SimpleNamespace

from connectors.status import build_status_report

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _pos(symbol, side, mv, upl, uplpc, ipl, iplpc):
    return SimpleNamespace(
        symbol=symbol,
        side=side,
        market_value=mv,
        unrealized_pl=upl,
        unrealized_plpc=uplpc,
        unrealized_intraday_pl=ipl,
        unrealized_intraday_plpc=iplpc,
        qty="1",
    )


SNAP = {"equity": 105000.0, "last_equity": 104000.0, "cash": 2500.0}


def test_header_and_positions_render():
    positions = [
        _pos("NVDA", "long", 9950.0, 220.0, 0.023, 48.0, 0.005),
        _pos("AMD", "short", 9720.0, 105.0, 0.011, -19.0, -0.002),
    ]
    rep = build_status_report(SNAP, positions, starting_capital=100000.0)
    ok = (
        "Equity: $105,000  (cash $2,500)" in rep
        and "Total: +5.00% (+$5,000)" in rep
        and "Today: +0.96% (+$1,000)" in rep
        and "Open positions: 2 | Unrealized P&L: +$325" in rep
        and "⬆ NVDA  mv $9,950 | since +2.30% +$220 | today +0.50% +$48" in rep
        and "⬇ AMD  mv $9,720 | since +1.10% +$105 | today -0.20% -$19" in rep
    )
    check("header_and_positions_render", ok, rep.replace("\n", " ⏎ "))


def test_short_gain_shows_positive_signed_fields():
    # A short that fell in price → Alpaca reports POSITIVE unrealized → render as-is.
    positions = [_pos("TSLA", "short", 5000.0, 150.0, 0.03, 75.0, 0.015)]
    rep = build_status_report(SNAP, positions, 100000.0)
    ok = (
        "⬇ TSLA  mv $5,000 | since +3.00% +$150 | today +1.50% +$75" in rep and "-$150" not in rep
    )  # we did NOT flip the sign
    check("short_gain_shows_positive_signed_fields", ok, rep.replace("\n", " ⏎ "))


def test_no_positions_shows_header_and_message():
    rep = build_status_report(SNAP, [], 100000.0)
    ok = (
        "Equity: $105,000" in rep
        and "Total: +5.00%" in rep
        and "Open positions: 0 | Unrealized P&L: +$0" in rep
        and "No open positions." in rep
    )
    check("no_positions_shows_header_and_message", ok, rep.replace("\n", " ⏎ "))


def test_missing_last_equity_omits_daily():
    snap = {"equity": 105000.0, "last_equity": None, "cash": 2500.0}
    rep = build_status_report(snap, [], 100000.0)
    ok = "Today:" not in rep and "Total: +5.00%" in rep and "Equity: $105,000" in rep
    check("missing_last_equity_omits_daily", ok, rep.replace("\n", " ⏎ "))


def test_missing_equity_degrades():
    rep = build_status_report({"equity": None, "last_equity": None, "cash": None}, [], 100000.0)
    # never raises; shows n/a equity and still the positions summary
    ok = "Equity: n/a" in rep and "Today:" not in rep and "Open positions: 0" in rep
    check("missing_equity_degrades", ok, rep.replace("\n", " ⏎ "))


def test_position_missing_field_renders_na():
    p = SimpleNamespace(
        symbol="X",
        side="long",
        market_value=None,
        unrealized_pl=None,
        unrealized_plpc=None,
        unrealized_intraday_pl=10.0,
        unrealized_intraday_plpc=0.01,
        qty="1",
    )
    rep = build_status_report(SNAP, [p], 100000.0)
    ok = "⬆ X  mv n/a | since n/a n/a | today +1.00% +$10" in rep
    check("position_missing_field_renders_na", ok, rep.replace("\n", " ⏎ "))


if __name__ == "__main__":
    test_header_and_positions_render()
    test_short_gain_shows_positive_signed_fields()
    test_no_positions_shows_header_and_message()
    test_missing_last_equity_omits_daily()
    test_missing_equity_degrades()
    test_position_missing_field_renders_na()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} status-report checks passed")
    sys.exit(0 if passed == len(results) else 1)
