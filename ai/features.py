"""
ai/features.py — typed FeatureSet + pure builder.

A FeatureSet is the single structured input the reasoning agents consume. It is
assembled from already-computed outputs (strategy signals, macro regime, risk
check, fundamentals) into namespaced blocks, plus OPTIONAL slots that are None
until a real feature provider supplies them:

    Required namespaces : technical, event, fundamental, macro, risk
    Optional slots      : sentiment, options, insider   (None when unavailable)

Pure and side-effect free. Every number is coerced to a native Python float (or
None); the whole structure is JSON / Redis-checkpoint safe. No values are
invented here — absent inputs become empty blocks or None, never fabricated.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Optional


def _f(x):
    """Native float, or None for None / non-finite."""
    if x is None or isinstance(x, bool):
        return None if x is None else x
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _native(x) -> Any:
    """Recursively coerce to JSON-safe native types (float/None/str/bool/list/dict)."""
    if isinstance(x, dict):
        return {str(k): _native(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_native(v) for v in x]
    if isinstance(x, bool) or x is None or isinstance(x, str):
        return x
    if isinstance(x, (int, float)):
        return _f(x)
    # numpy scalars / Decimals / etc.
    coerced = _f(x)
    return coerced if coerced is not None else str(x)


@dataclass
class FeatureSet:
    """Structured, namespaced features for the reasoning layer."""

    technical: dict
    event: dict
    fundamental: dict
    macro: dict
    risk: dict
    sentiment: Optional[dict] = None
    options: Optional[dict] = None
    insider: Optional[dict] = None

    NAMESPACES = ("technical", "event", "fundamental", "macro", "risk")
    OPTIONAL = ("sentiment", "options", "insider")

    def to_dict(self) -> dict:
        """JSON-safe dict of all blocks (native floats / None)."""
        return {k: _native(v) for k, v in asdict(self).items()}

    def available_blocks(self) -> list[str]:
        """Names of blocks actually present (optional slots only if not None)."""
        blocks = list(self.NAMESPACES)
        blocks += [o for o in self.OPTIONAL if getattr(self, o) is not None]
        return blocks

    def unavailable_blocks(self) -> list[str]:
        return [o for o in self.OPTIONAL if getattr(self, o) is None]


def build_feature_set(
    *,
    pairs_signals: list[dict] | None = None,
    pead_signals: list[dict] | None = None,
    macro_regime: dict | None = None,
    risk_check: dict | None = None,
    fundamental: dict | None = None,
    optional_blocks: dict | None = None,
) -> FeatureSet:
    """
    Assemble a FeatureSet from precomputed outputs. Pure. Optional sentiment /
    options / insider blocks come via `optional_blocks` (e.g. from the feature
    provider registry); any slot left out stays None.
    """
    pairs_signals = pairs_signals or []
    pead_signals = pead_signals or []
    macro_regime = macro_regime or {}
    risk_check = risk_check or {}
    optional_blocks = optional_blocks or {}

    technical = {
        "pairs_count": float(len(pairs_signals)),
        "pairs": [
            {
                "pair": list(s.get("pair", [])),
                "z_score": _f(s.get("z_score")),
                "hedge_ratio": _f(s.get("hedge_ratio")),
                "half_life": _f(s.get("half_life")),
                "side": s.get("side"),
                "confidence": _f(s.get("confidence")),
            }
            for s in pairs_signals
        ],
    }

    event = {
        "pead_count": float(len(pead_signals)),
        "pead": [
            {
                "ticker": s.get("ticker"),
                "earnings_surprise_pct": _f(s.get("earnings_surprise_pct")),
                "revenue_surprise_pct": _f(s.get("revenue_surprise_pct")),
                "sentiment_score": _f(s.get("sentiment_score")),
                "confidence": _f(s.get("confidence")),
                "drift_direction": s.get("drift_direction"),
            }
            for s in pead_signals
        ],
    }

    macro = {
        "regime": macro_regime.get("regime"),
        "vix": _f(macro_regime.get("vix")),
        "yield_curve_spread": _f(macro_regime.get("yield_curve_spread")),
        "growth": _f(macro_regime.get("growth")),
        "confidence": _f(macro_regime.get("confidence")),
    }

    risk = {
        "passed": bool(risk_check["passed"]) if "passed" in risk_check else None,
        "var_95": _f(risk_check.get("var_95")),
        "max_drawdown": _f(risk_check.get("max_drawdown")),
        "gross_exposure": _f(risk_check.get("gross_exposure")),
        "net_exposure": _f(risk_check.get("net_exposure")),
    }

    fs = FeatureSet(
        technical=technical,
        event=event,
        fundamental=_native(fundamental or {}),
        macro=macro,
        risk=risk,
    )

    for slot in FeatureSet.OPTIONAL:
        block = optional_blocks.get(slot)
        if block is not None:
            setattr(fs, slot, _native(block))

    return fs
