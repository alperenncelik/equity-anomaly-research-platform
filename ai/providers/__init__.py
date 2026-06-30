"""
ai/providers/ — feature provider interface + registry.

A FeatureProvider supplies ONE optional FeatureSet block (sentiment / options /
insider). The registry aggregates only providers that report available() == True
and produce a non-None block; everything else is omitted (never fabricated).

Adding a future feature source = implement FeatureProvider, register it, and
flip its env flag so available() returns True.

    from ai.providers import get_feature_registry
    blocks = get_feature_registry().aggregate(ctx)   # {"sentiment": {...}, ...}
"""

from __future__ import annotations

import logging
from typing import Optional, Protocol, runtime_checkable

log = logging.getLogger(__name__)

# Optional FeatureSet slots a provider may fill.
VALID_SLOTS = ("sentiment", "options", "insider")


@runtime_checkable
class FeatureProvider(Protocol):
    name: str
    slot: str

    def available(self) -> bool:
        """True only when a real backend + its config/env flag are present."""
        ...

    def features_for(self, ctx: dict) -> Optional[dict]:
        """Return this provider's block, or None if it cannot produce one."""
        ...


class FeatureProviderRegistry:
    def __init__(self) -> None:
        self._providers: list[FeatureProvider] = []

    def register(self, provider: FeatureProvider) -> FeatureProvider:
        if getattr(provider, "slot", None) not in VALID_SLOTS:
            raise ValueError(
                f"provider {provider!r} has invalid slot {getattr(provider, 'slot', None)!r}"
            )
        self._providers.append(provider)
        return provider

    def providers(self) -> list[FeatureProvider]:
        return list(self._providers)

    def available_providers(self) -> list[FeatureProvider]:
        out = []
        for p in self._providers:
            try:
                if p.available():
                    out.append(p)
            except Exception as e:  # a broken provider must not break the registry
                log.warning(
                    "[features] provider %s available() raised: %s", getattr(p, "name", p), e
                )
        return out

    def aggregate(self, ctx: dict | None = None) -> dict:
        """{slot: block} for available providers that yield a non-None block."""
        ctx = ctx or {}
        blocks: dict[str, dict] = {}
        for p in self.available_providers():
            try:
                block = p.features_for(ctx)
            except Exception as e:
                log.warning("[features] provider %s features_for raised: %s", p.name, e)
                continue
            if block is not None:
                blocks[p.slot] = block
        return blocks


# ── documented singleton ────────────────────────────────────────────────────────
_registry: FeatureProviderRegistry | None = None


def get_feature_registry() -> FeatureProviderRegistry:
    """Process-wide registry, populated on first use with the built-in (currently
    inert) providers."""
    global _registry
    if _registry is None:
        _registry = FeatureProviderRegistry()
        _register_builtin(_registry)
    return _registry


def _register_builtin(reg: FeatureProviderRegistry) -> None:
    # Built-in providers are inert (available() == False) until real backends +
    # env flags exist. Imported tolerantly so the registry works even before the
    # provider modules land, and so one broken provider never blocks startup.
    for modpath, clsname in (
        ("ai.providers.sentiment", "SentimentFeatureProvider"),
        ("ai.providers.options", "OptionsFeatureProvider"),
        ("ai.providers.insider", "InsiderFeatureProvider"),
    ):
        try:
            mod = __import__(modpath, fromlist=[clsname])
            reg.register(getattr(mod, clsname)())
        except Exception as e:
            log.debug("[features] built-in provider %s unavailable: %s", clsname, e)
