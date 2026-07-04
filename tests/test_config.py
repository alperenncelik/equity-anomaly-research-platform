"""
test_config.py — unified settings (config/settings.py) tests, network-free.

Verifies defaults match the prior hard-coded values, env overrides flow through
to DataLayerConfig / RiskLimits unchanged, and malformed values fail fast.
"""

import os
import sys

import pydantic

from config.settings import get_settings, reload_settings
from connectors.data_config import DataLayerConfig
from risk.config import RiskLimits

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _clear(*names):
    for n in names:
        os.environ.pop(n, None)


def test_defaults_match_prior():
    _clear("RISK_GROSS_EXPOSURE_LIMIT", "MARKETDATA_TTL_CLOSES_SEC", "RISK_CORRELATION_ENABLED")
    reload_settings()
    rl = RiskLimits.from_env()
    dl = DataLayerConfig.from_env()
    ok = (
        rl.gross_exposure_limit == 1.50
        and rl.single_position_limit == 0.10
        and rl.max_positions_per_strategy == 10
        and rl.returns_lookback == 252
        and rl.correlation_enabled is False
        and dl.ttl_closes == 300.0
        and dl.rate_polygon == 5
    )
    check(
        "settings_defaults",
        ok,
        f"max_pos={rl.max_positions_per_strategy} gross={rl.gross_exposure_limit}",
    )


def test_recalibrated_defaults():
    # The institutional-grade recalibration values (see docs/platform/parameter_rationale.md).
    _clear(
        "RISK_NET_EXPOSURE_LIMIT",
        "RISK_MAX_POSITIONS_PER_STRATEGY",
        "PAIRS_FORMATION_DAYS",
        "PAIRS_ZSCORE_DAYS",
        "PAIRS_MIN_OBSERVATIONS",
        "PAIRS_Z_ENTRY",
        "MACRO_GROWTH_SERIES",
        "MACRO_GROWTH_CUTOFF",
    )
    s = reload_settings()
    rl = RiskLimits.from_env()
    ok = (
        rl.net_exposure_limit == 0.50  # T4 partial neutrality
        and rl.max_positions_per_strategy == 10  # T3 diversification
        and s.pairs_formation_days == 252  # T2 formation window
        and s.pairs_zscore_days == 60
        and s.pairs_min_observations == 200
        and s.pairs_z_entry == 2.0  # T5 entry threshold
        and s.macro_growth_series == "CFNAIMA3"  # T1 growth signal
        and s.macro_growth_cutoff == 0.0
    )
    check(
        "recalibrated_defaults",
        ok,
        f"net={rl.net_exposure_limit} formation={s.pairs_formation_days} "
        f"z_entry={s.pairs_z_entry} growth={s.macro_growth_series}",
    )


def test_env_override_flows_through():
    os.environ["RISK_GROSS_EXPOSURE_LIMIT"] = "2.0"
    os.environ["MARKETDATA_TTL_CLOSES_SEC"] = "123"
    os.environ["RISK_CORRELATION_ENABLED"] = "true"
    reload_settings()
    rl = RiskLimits.from_env()
    dl = DataLayerConfig.from_env()
    ok = (
        rl.gross_exposure_limit == 2.0 and dl.ttl_closes == 123.0 and rl.correlation_enabled is True
    )
    _clear("RISK_GROSS_EXPOSURE_LIMIT", "MARKETDATA_TTL_CLOSES_SEC", "RISK_CORRELATION_ENABLED")
    reload_settings()
    check("env_override_flows_through", ok, f"gross={rl.gross_exposure_limit} ttl={dl.ttl_closes}")


def test_fail_fast_on_bad_value():
    os.environ["RISK_GROSS_EXPOSURE_LIMIT"] = "not_a_number"
    raised = False
    try:
        reload_settings()
    except pydantic.ValidationError:
        raised = True
    finally:
        _clear("RISK_GROSS_EXPOSURE_LIMIT")
        reload_settings()
    check("fail_fast_on_bad_value", raised)


def test_section_views():
    reload_settings()
    s = get_settings()
    ok = (
        "marketdata_ttl_closes_sec" in s.data
        and "risk_gross_exposure_limit" in s.risk
        and s.analytics["analytics_benchmark"] == "SPY"
        and s.broker_cfg["broker"] == "alpaca"
        and set(s.ai)
        == {"feature_sentiment_enabled", "feature_options_enabled", "feature_insider_enabled"}
    )
    check("section_views", ok, f"broker={s.broker_cfg}")


if __name__ == "__main__":
    test_defaults_match_prior()
    test_recalibrated_defaults()
    test_env_override_flows_through()
    test_fail_fast_on_bad_value()
    test_section_views()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} config checks passed")
    sys.exit(0 if passed == len(results) else 1)
