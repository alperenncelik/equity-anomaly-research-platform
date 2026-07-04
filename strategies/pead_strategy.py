"""
strategies/pead_strategy.py

Post-Earnings Announcement Drift (PEAD).

Idea (unchanged):
  After an earnings surprise, the stock tends to keep drifting in the direction
  of the surprise for days-to-weeks. We trade in the direction of a high-quality
  surprise, confirmed by call sentiment.

Quality is now assessed on more than EPS alone:
  1. Earnings surprise   = (actual EPS  - consensus EPS)  / |consensus EPS|
  2. Revenue surprise    = (actual rev  - consensus rev)  / |consensus rev|
  3. Fundamental filters = liquidity/size floor + EPS/revenue confirmation
  4. FinBERT sentiment on the earnings-call snippet

Each enhancement degrades gracefully: when revenue or fundamental data is
unavailable, that term is simply skipped rather than blocking the signal.

No LLM. FinBERT runs locally on Spark 1 (:8020).
"""

from __future__ import annotations

import logging
import os
from datetime import date
from typing import Literal, Optional

import requests

from config.settings import get_settings
from connectors.market_data import MarketDataService, get_market_data_service
from graph.state import PEADSignal

log = logging.getLogger(__name__)

FINBERT_URL = os.getenv("FINBERT_URL", "http://localhost:8020")  # local in prod, mock in dev

# Only trade earnings from last N days (drift typically lasts 1–60 days)
EARNINGS_LOOKBACK_DAYS = 5
SURPRISE_THRESHOLD = 0.03  # 3% blended surprise minimum to signal
SENTIMENT_THRESHOLD = 0.15  # FinBERT score magnitude
REVENUE_SURPRISE_THRESHOLD = 0.02  # 2% — used for EPS/revenue conflict detection

# Blend weights for the combined surprise (when revenue is available)
EPS_WEIGHT = 0.6
REVENUE_WEIGHT = 0.4

# Fundamental filter — applied only when the datum is available
MIN_MARKET_CAP_USD = 2_000_000_000.0  # skip micro/small caps (thin, gappy drift)

REGIME_SCALE = {"risk_on": 1.0, "neutral": 0.7, "risk_off": 0.0}


def run_pead_strategy(
    regime: Literal["risk_on", "neutral", "risk_off"],
    market_data: Optional[MarketDataService] = None,
    today: Optional[str] = None,
) -> list[PEADSignal]:
    """
    Returns PEADSignals for recently reported earnings that pass the data-quality,
    surprise, fundamental, and sentiment gates.

    Args:
        regime:      Macro regime. risk_off = no signals.
        market_data: injected data service. Defaults to the shared singleton.
        today:       ISO date used for the "report must be strictly past" gate.
                     Defaults to date.today() (injectable for tests).
    """
    if REGIME_SCALE[regime] == 0.0:
        log.info("[pead] risk_off — skipping PEAD signals")
        return []

    md = market_data if market_data is not None else get_market_data_service()
    today = today or date.today().isoformat()
    max_abs = get_settings().pead_max_abs_surprise
    earnings = md.get_recent_earnings(lookback_days=EARNINGS_LOOKBACK_DAYS)
    signals: list[PEADSignal] = []

    for e in earnings:
        ticker = e["ticker"]

        # ── Data quality: only trade a real, already-announced, plausible EPS ──
        if not _is_strictly_past(e.get("report_date"), today):
            log.debug(
                "[pead] %s report_date %s not strictly past — skipping",
                ticker,
                e.get("report_date"),
            )
            continue
        eps_surprise = _eps_surprise(e.get("actual_eps"), e.get("consensus_eps"), max_abs)
        if eps_surprise is None:
            # None = not reported / actual==0 placeholder / implausible artifact.
            continue

        # Revenue is genuinely unavailable on the current EODHD plan → None (not 0).
        rev_surprise = _calc_surprise(e.get("revenue_actual"), e.get("revenue_estimate"))

        blended = _blend_surprise(eps_surprise, rev_surprise)
        if abs(blended) < SURPRISE_THRESHOLD:
            continue

        # ── Fundamental filters (skip low-quality names) ──────────────────────
        fundamentals = _safe_fundamentals(md, ticker)
        ok, reason = _passes_fundamental_filters(eps_surprise, rev_surprise, fundamentals)
        if not ok:
            log.debug("[pead] %s filtered out: %s", ticker, reason)
            continue

        # ── Sentiment confirmation (None when not computed — no transcript) ───
        sentiment = _get_sentiment(ticker, e.get("transcript_snippet", ""), md)
        # Math is unchanged: an unavailable sentiment contributes 0 (neutral),
        # but it is STORED as None so consumers never show a misleading 0.
        combined = (blended + (sentiment or 0.0)) / 2.0

        if abs(combined) < max(SURPRISE_THRESHOLD, SENTIMENT_THRESHOLD):
            continue

        direction: Literal["long", "short", "skip"] = (
            "long" if combined > 0 else "short" if combined < 0 else "skip"
        )
        confidence = _confidence(blended, rev_surprise, sentiment, regime)

        signals.append(
            PEADSignal(
                ticker=ticker,
                earnings_surprise_pct=round(float(eps_surprise), 4),
                revenue_surprise_pct=(
                    round(float(rev_surprise), 4) if rev_surprise is not None else None
                ),
                sentiment_score=(round(float(sentiment), 4) if sentiment is not None else None),
                drift_direction=direction,
                confidence=round(float(confidence), 3),
                catalyst_date=e["report_date"],
            )
        )
        log.debug(
            "[pead] %s eps=%.2f%% rev=%s sent=%s conf=%.2f → %s",
            ticker,
            eps_surprise * 100,
            f"{rev_surprise*100:.2f}%" if rev_surprise is not None else "n/a",
            f"{sentiment:.3f}" if sentiment is not None else "n/a",
            confidence,
            direction,
        )

    log.info("[pead] %d PEAD signal(s) generated", len(signals))
    return signals


# ── Data-quality helpers ────────────────────────────────────────────────────────


def _is_strictly_past(report_date, today: str) -> bool:
    """True only if report_date is a valid date strictly before `today` (already
    announced). Missing/unparseable/today/future → False (don't trade)."""
    if not report_date:
        return False
    try:
        return date.fromisoformat(str(report_date)) < date.fromisoformat(today)
    except ValueError:
        return False


def _eps_surprise(actual, consensus, max_abs: float) -> Optional[float]:
    """
    EPS surprise (actual - consensus) / |consensus|, or None when the datum is
    not usable:
      * actual is None                         → not reported
      * consensus is None or 0                 → can't normalize
      * actual == 0 with non-zero consensus    → EODHD 'not reported' placeholder
        (a genuine break-even EPS is rare; skipping it is far safer than emitting
        a phantom ±100% signal — see scripts/audit_pead_earnings.py)
      * |surprise| > max_abs                   → implausible data artifact
    """
    if actual is None or consensus is None:
        return None
    try:
        a, c = float(actual), float(consensus)
    except (TypeError, ValueError):
        return None
    if c == 0 or a == 0:
        return None
    surprise = (a - c) / abs(c)
    if abs(surprise) > max_abs:
        return None
    return surprise


# ── Surprise math ──────────────────────────────────────────────────────────────


def _calc_surprise(actual, consensus) -> Optional[float]:
    """(actual - consensus) / |consensus|. Returns None when data is missing."""
    if actual is None or consensus is None or consensus == 0:
        return None
    return (float(actual) - float(consensus)) / abs(float(consensus))


def _blend_surprise(eps_surprise: Optional[float], rev_surprise: Optional[float]) -> float:
    """Combine EPS and revenue surprise. Falls back to whichever is available."""
    if eps_surprise is None and rev_surprise is None:
        return 0.0
    if rev_surprise is None:
        return eps_surprise or 0.0
    if eps_surprise is None:
        return rev_surprise
    return EPS_WEIGHT * eps_surprise + REVENUE_WEIGHT * rev_surprise


# ── Fundamental filters ─────────────────────────────────────────────────────────


def _safe_fundamentals(md, ticker: str) -> dict:
    """Fetch fundamentals defensively. Any failure (incl. a provider without the
    method, or a plan that lacks the endpoint) yields {} → filters are skipped."""
    getter = getattr(md, "get_fundamentals", None)
    if getter is None:
        return {}
    try:
        return getter(ticker) or {}
    except Exception as e:
        log.debug("[pead] fundamentals unavailable for %s: %s", ticker, e)
        return {}


def _passes_fundamental_filters(eps_surprise, rev_surprise, fundamentals) -> tuple[bool, str]:
    """Each filter applies only if its datum is present; missing data = pass."""
    market_cap = fundamentals.get("market_cap")
    if market_cap is not None and market_cap < MIN_MARKET_CAP_USD:
        return False, f"market cap ${market_cap:,.0f} < ${MIN_MARKET_CAP_USD:,.0f}"

    # Confirmation: a meaningful EPS beat alongside a meaningful revenue MISS
    # (or vice-versa) is a low-quality, mixed report — drop it.
    if eps_surprise is not None and rev_surprise is not None and eps_surprise != 0:
        conflict = (eps_surprise > 0) != (rev_surprise > 0)
        if conflict and abs(rev_surprise) >= REVENUE_SURPRISE_THRESHOLD:
            return False, "EPS/revenue surprise conflict"

    return True, ""


# ── Sentiment + confidence ───────────────────────────────────────────────────────


def _get_sentiment(ticker: str, text: str, md=None) -> Optional[float]:
    """Sentiment in [-1, +1] for a name, or None when not computed.

    Inert until FEATURE_SENTIMENT_ENABLED=true (preserves today's behavior). When
    enabled, switches on sentiment_backend:
      - "llm" (default): score recent news via the shared LLM scorer
        (ai.news_sentiment.score_news), using the injected MarketDataService.
      - "finbert": legacy FinBERT endpoint on the transcript snippet (`text`).
    Never raises into the caller."""
    s = get_settings()
    if not s.feature_sentiment_enabled:
        return None  # sentiment layer inert until explicitly enabled
    if s.sentiment_backend == "finbert":
        return _finbert_sentiment(ticker, text)

    # ── "llm" backend: recent news → shared scorer ────────────────────────────
    try:
        if md is None:
            from connectors.market_data import get_market_data_service

            md = get_market_data_service()
        news = md.get_news(ticker, limit=s.sentiment_max_headlines)
    except Exception as e:
        log.warning("[pead] news fetch failed for %s: %s", ticker, e)
        return None
    from ai.news_sentiment import score_news

    return score_news(news)


def _finbert_sentiment(ticker: str, text: str) -> Optional[float]:
    """Legacy FinBERT-server path (future "finbert" adapter). Returns a score in
    [-1, +1], or None when there is no transcript or the endpoint is unavailable."""
    if not text.strip():
        return None
    try:
        resp = requests.post(
            f"{FINBERT_URL}/sentiment",
            json={"text": text[:512]},  # FinBERT max tokens
            timeout=5,
        )
        resp.raise_for_status()
        data = resp.json()
        label = data.get("label", "neutral")
        score = float(data.get("score", 0.0))
        return score if label == "positive" else (-score if label == "negative" else 0.0)
    except Exception as e:
        log.warning("[pead] FinBERT unavailable for %s: %s", ticker, e)
        return None


def _confidence(blended_surprise, rev_surprise, sentiment, regime) -> float:
    """
    Confidence in [0, 1]: surprise magnitude (saturating at ~10%), boosted only
    when an AVAILABLE revenue/sentiment datum confirms the EPS sign, then scaled
    by regime. When revenue and sentiment are unavailable (EPS-only), no boost is
    applied — so confidence reflects the lack of confirmation.
    """
    base = min(abs(blended_surprise) / 0.10, 1.0)
    boost = 1.0
    if rev_surprise is not None and blended_surprise != 0:
        boost *= 1.1 if (rev_surprise > 0) == (blended_surprise > 0) else 0.8
    if sentiment is not None and sentiment != 0 and blended_surprise != 0:
        boost *= 1.1 if (sentiment > 0) == (blended_surprise > 0) else 0.8
    return min(base * boost * REGIME_SCALE[regime], 1.0)
