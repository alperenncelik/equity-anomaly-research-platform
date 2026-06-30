"""
test_logging.py — logging setup (config/logging_setup.py), network-free.

Covers correlation-id injection, secret redaction, JSON formatting, and an
idempotent setup_logging().
"""

import json
import logging
import sys

from config.logging_setup import (
    CorrelationIdFilter,
    JsonFormatter,
    RedactionFilter,
    get_correlation_id,
    set_correlation_id,
    setup_logging,
)

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _record(msg, args=()):
    return logging.LogRecord("t", logging.INFO, __file__, 1, msg, args, None)


def test_correlation_id_injected():
    set_correlation_id("run-2026-06-29")
    rec = _record("hello")
    CorrelationIdFilter().filter(rec)
    ok = rec.correlation_id == "run-2026-06-29" and get_correlation_id() == "run-2026-06-29"
    set_correlation_id("-")
    check("correlation_id_injected", ok, f"id={rec.correlation_id}")


def test_secret_redaction():
    rec = _record("connecting api_key=SK_live_abc123 and Bearer tok_999")
    RedactionFilter().filter(rec)
    out = rec.getMessage()
    ok = "SK_live_abc123" not in out and "tok_999" not in out and "***" in out
    check("secret_redaction", ok, f"msg={out}")


def test_json_formatter_valid():
    rec = _record("hi %s", ("there",))
    rec.correlation_id = "abc"
    line = JsonFormatter().format(rec)
    try:
        obj = json.loads(line)
        ok = (
            obj["message"] == "hi there"
            and obj["correlation_id"] == "abc"
            and obj["level"] == "INFO"
        )
    except (ValueError, KeyError):
        ok = False
    check("json_formatter_valid", ok, f"line={line}")


def test_setup_idempotent():
    setup_logging(level="INFO", json_format=False)
    n1 = len(logging.getLogger().handlers)
    setup_logging(level="INFO", json_format=False)
    n2 = len(logging.getLogger().handlers)
    ok = n1 == n2 == 1  # handlers replaced, not accumulated
    check("setup_idempotent", ok, f"handlers={n1}->{n2}")


if __name__ == "__main__":
    test_correlation_id_injected()
    test_secret_redaction()
    test_json_formatter_valid()
    test_setup_idempotent()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} logging checks passed")
    sys.exit(0 if passed == len(results) else 1)
