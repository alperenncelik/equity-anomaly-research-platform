"""
test_news_sentiment.py — shared news → sentiment scorer, network-free (fake LLM).
"""

import sys

from ai.news_sentiment import score_news
from config.settings import reload_settings

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


reload_settings()  # defaults: min_headlines 1, max 10
_NEWS = [
    {"title": "Company beats earnings, raises guidance"},
    {"title": "Analysts upgrade the stock"},
]


def _chat_returning(payload):
    def _fake(**kwargs):
        _fake.kwargs = kwargs
        return payload

    return _fake


def test_score_bounded_and_native_float():
    out = score_news(_NEWS, chat_fn=_chat_returning('{"score": 0.6}'))
    ok = type(out) is float and out == 0.6
    check("score_bounded_and_native_float", ok, f"out={out}")


def test_score_clamped_to_range():
    hi = score_news(_NEWS, chat_fn=_chat_returning('{"score": 4.2}'))
    lo = score_news(_NEWS, chat_fn=_chat_returning('{"score": -9}'))
    check("score_clamped_to_range", hi == 1.0 and lo == -1.0, f"hi={hi} lo={lo}")


def test_no_headlines_returns_none_no_call():
    called = {"n": 0}

    def _fake(**k):
        called["n"] += 1
        return '{"score": 0.5}'

    out = score_news([], chat_fn=_fake)
    # below min_headlines → None, and we should not even call the LLM
    check(
        "no_headlines_returns_none_no_call",
        out is None and called["n"] == 0,
        f"out={out} calls={called['n']}",
    )


def test_parse_failure_returns_none():
    out = score_news(_NEWS, chat_fn=_chat_returning("not json at all"))
    check("parse_failure_returns_none", out is None, f"out={out}")


def test_backend_error_returns_none_no_raise():
    def _boom(**k):
        raise RuntimeError("LLM down")

    out = score_news(_NEWS, chat_fn=_boom)
    check("backend_error_returns_none_no_raise", out is None, f"out={out}")


def test_nonfinite_returns_none():
    out = score_news(_NEWS, chat_fn=_chat_returning('{"score": "NaN"}'))
    check("nonfinite_returns_none", out is None, f"out={out}")


def test_low_temperature_strict_json_call():
    fake = _chat_returning('{"score": 0.1}')
    score_news(_NEWS, chat_fn=fake)
    k = fake.kwargs
    ok = k["temperature"] == 0.0 and k["json_mode"] is True and k["backend"] == "deepseek-chat"
    check("low_temperature_strict_json_call", ok, f"kwargs={k}")


if __name__ == "__main__":
    test_score_bounded_and_native_float()
    test_score_clamped_to_range()
    test_no_headlines_returns_none_no_call()
    test_parse_failure_returns_none()
    test_backend_error_returns_none_no_raise()
    test_nonfinite_returns_none()
    test_low_temperature_strict_json_call()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} news-sentiment checks passed")
    sys.exit(0 if passed == len(results) else 1)
