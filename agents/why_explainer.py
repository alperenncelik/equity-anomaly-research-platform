"""
agents/why_explainer.py — per-position rationale for the /why Telegram command.

Two parts:
  * build_why_report(...) — PURE, deterministic given explain_fn. Renders the
    REAL figures (from graph state) by CODE and appends a one-sentence "→"
    explanation per position produced by the injected explain_fn.
  * llm_explain(items) — the default explain_fn: ONE batched LLM call that
    returns {id: one_sentence}. The LLM ONLY explains; it never produces or
    alters numbers (CLAUDE.md rule 2). On any error it returns {} so the report
    degrades to numbers-only.

All output is English. All figures are native Python floats rendered as strings;
the report is a plain string (JSON/checkpoint-irrelevant — it's a chat message).
"""

from __future__ import annotations

import json
import logging
from typing import Callable, Optional

from agents.llm_client import chat

log = logging.getLogger(__name__)

EXPLAIN_BACKEND = "deepseek-chat"

SYSTEM_PROMPT = (
    "You are a hedge-fund analyst. For each position you receive an id and a set "
    "of PRECOMPUTED figures. In ONE short, plain-English sentence per position, "
    "explain why the position was taken, using ONLY the figures provided. Do NOT "
    "invent, alter, round, or add any numbers, tickers, or facts beyond those "
    "given. Respond ONLY with a JSON object mapping each id to its one sentence."
)

NO_BRIEF = "No active brief for today yet."

ExplainFn = Callable[[list[dict]], dict]


# ── number formatting (CODE prints these — never the LLM) ─────────────────────


def _f(x) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return 0.0
    return v if v == v else 0.0  # drop NaN


def _macro_header(macro: dict) -> str:
    regime = str(macro.get("regime", "?")).upper()
    return (
        f"Regime: {regime} (VIX {_f(macro.get('vix')):.1f} | "
        f"10Y-2Y {_f(macro.get('yield_curve_spread')):+.2f}% | "
        f"growth {_f(macro.get('growth')):+.2f})"
    )


def _pairs_figures(p: dict) -> str:
    return (
        f"z={_f(p.get('z_score')):.2f} | half-life {_f(p.get('half_life')):.0f}d | "
        f"hedge {_f(p.get('hedge_ratio')):.2f} | cointegrated (p<0.05)"
    )


def _pct_or_na(x) -> str:
    """Signed percent, or 'n/a' when the datum is genuinely unavailable (None)."""
    return f"{x * 100:+.1f}%" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _signed_or_na(x) -> str:
    return f"{x:+.2f}" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _pead_figures(p: dict) -> str:
    # Unavailable revenue / sentiment render as 'n/a', NEVER as a misleading 0.
    return (
        f"EPS surprise {_pct_or_na(p.get('earnings_surprise_pct'))} | "
        f"rev surprise {_pct_or_na(p.get('revenue_surprise_pct'))} | "
        f"sentiment {_signed_or_na(p.get('sentiment_score'))} | "
        f"catalyst {p.get('catalyst_date', 'n/a')}"
    )


# ── pure report builder ───────────────────────────────────────────────────────


def build_why_report(
    portfolio_signals: list[dict],
    pairs_signals: list[dict],
    pead_signals: list[dict],
    macro_regime: dict,
    explain_fn: Optional[ExplainFn] = None,
    run_label: str = "",
) -> str:
    """
    Render the /why report. `explain_fn(items)` returns {id: sentence}; if it is
    None, raises, or omits an id, that position is shown numbers-only. Returns the
    NO_BRIEF message when there are no positions.
    """
    if not portfolio_signals:
        return NO_BRIEF

    pairs_by_id = {f"{s['pair'][0]}-{s['pair'][1]}": s for s in pairs_signals if s.get("pair")}
    pead_by_ticker = {s["ticker"]: s for s in pead_signals if s.get("ticker")}

    # Build per-position items (id + the EXACT figures string the LLM may use).
    items: list[dict] = []
    seen: dict[str, int] = {}
    for sig in portfolio_signals:
        ticker = sig["ticker"]
        pid = sig.get("pair_id")
        if pid and pid in pairs_by_id:
            figures = _pairs_figures(pairs_by_id[pid])
            label = f"pairs {pid}"
        elif pead_by_ticker.get(ticker):
            figures = _pead_figures(pead_by_ticker[ticker])
            label = "pead"
        else:
            # gp (and any future systematic-factor book) carries its own code-rendered
            # rationale on the signal itself -- there is no separate per-name source list
            # to join back to, as pairs/pead have. Empty for anything that set nothing.
            figures = str(sig.get("figures") or "")
            label = str(sig.get("strategy", "?"))

        # unique id (a ticker repeats only in pathological books)
        n = seen.get(ticker, 0)
        seen[ticker] = n + 1
        item_id = ticker if n == 0 else f"{ticker}#{n}"

        items.append(
            {
                "id": item_id,
                "ticker": ticker,
                "side": sig["side"],
                "size_usd": _f(sig.get("size_usd")),
                "label": label,
                "figures": figures,
            }
        )

    # One batched explanation call; never let it raise.
    sentences: dict = {}
    if explain_fn is not None:
        try:
            sentences = (
                explain_fn([{k: it[k] for k in ("id", "side", "figures")} for it in items]) or {}
            )
        except Exception as e:
            log.warning("[why] explain_fn failed (%s) — numbers-only", e)
            sentences = {}

    header = f"🔍 Why — {run_label}" if run_label else "🔍 Why"
    lines = [header, _macro_header(macro_regime), ""]
    for it in items:
        arrow = "⬆" if it["side"] == "long" else "⬇"
        lines.append(f"{arrow} {it['ticker']} {it['side']} ${it['size_usd']:,.0f} [{it['label']}]")
        if it["figures"]:
            lines.append(f"   {it['figures']}")
        sentence = sentences.get(it["id"])
        if isinstance(sentence, str) and sentence.strip():
            lines.append(f"   → {sentence.strip()}")
    return "\n".join(lines)


# ── default explain_fn (batched LLM call; injectable chat) ────────────────────


def llm_explain(items: list[dict], *, chat_fn=None) -> dict:
    """Batched one-sentence explanations: {id: sentence}. Returns {} on any error
    so the report falls back to numbers-only. The LLM only explains the figures."""
    chat_fn = chat_fn or chat
    if not items:
        return {}
    user = (
        "Explain each position in ONE sentence using ONLY its figures.\n"
        + json.dumps(items, ensure_ascii=False)
        + '\nReturn JSON: {"<id>": "<one sentence>", ...}'
    )
    try:
        raw = chat_fn(
            backend=EXPLAIN_BACKEND,
            system=SYSTEM_PROMPT,
            user=user,
            temperature=0.2,
            max_tokens=min(80 * len(items) + 40, 800),
            json_mode=True,
        )
        data = json.loads(str(raw).replace("```json", "").replace("```", "").strip())
        return {str(k): str(v) for k, v in data.items() if isinstance(v, str)}
    except Exception as e:
        log.warning("[why] LLM explain failed: %s", e)
        return {}
