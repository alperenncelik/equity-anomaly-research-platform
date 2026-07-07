"""fundpanel -- OFFLINE point-in-time (PIT) fundamentals data layer for the next
research phase. Assembles EODHD historical quarterly statements into a
survivorship-free panel keyed by (ticker, knowable_date) and answers a
leak-guarded as-of query. Infrastructure only: no factor, no backtest, no
strategy, no live-path import. See docs/research/pit-universe.md for the
sibling PIT-universe conventions this mirrors.
"""

from __future__ import annotations

from fundpanel.panel import (
    FundamentalsPanel,
    build_panel,
    build_panel_from_membership,
    knowable_date,
)

__all__ = [
    "FundamentalsPanel",
    "build_panel",
    "build_panel_from_membership",
    "knowable_date",
]
