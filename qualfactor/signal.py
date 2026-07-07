"""qualfactor/signal.py -- PURE gross-profitability factor value with committed data hygiene.

    GP = (total_revenue - cost_of_revenue) / total_assets

computed by us from a fundpanel.as_of(ticker, date) row. We NEVER read the provider's
gross_profit (older quarters report COGS=null and a bogus gross_profit == revenue, which would
fabricate GP == revenue/assets). A name is rankable ONLY if the as-of quarter has all three line
items present with cost_of_revenue > 0 and total_assets > 0; anything else returns None
(dropped upstream, never imputed). Native floats. No network.
"""

from __future__ import annotations

import math

from qualfactor.params import REQUIRE_POSITIVE_ASSETS, REQUIRE_POSITIVE_COGS


def gross_profitability(
    row: dict | None,
    *,
    require_positive_cogs: bool = REQUIRE_POSITIVE_COGS,
    require_positive_assets: bool = REQUIRE_POSITIVE_ASSETS,
) -> float | None:
    """GP for one as-of fundamentals row, or None when the row fails data hygiene.

    Requires total_revenue, cost_of_revenue and total_assets all present and finite. With the
    committed gates, cost_of_revenue must be > 0 (this is what DROPS the COGS-null quarters whose
    provider gross_profit == revenue fallback would fabricate a value) and total_assets > 0."""
    if not row:
        return None
    rev, cogs, assets = (
        row.get("total_revenue"),
        row.get("cost_of_revenue"),
        row.get("total_assets"),
    )
    if rev is None or cogs is None or assets is None:
        return None
    try:
        rev, cogs, assets = float(rev), float(cogs), float(assets)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(rev) and math.isfinite(cogs) and math.isfinite(assets)):
        return None
    if require_positive_cogs and cogs <= 0.0:
        return None
    if require_positive_assets and assets <= 0.0:
        return None
    gp = (rev - cogs) / assets
    return gp if math.isfinite(gp) else None
