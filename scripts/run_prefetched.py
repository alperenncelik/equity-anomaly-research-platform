"""scripts/run_prefetched.py -- run an UNMODIFIED backtest/analysis script with the
EODHD price source served by LocalEODHDProvider (connectors/eodhd_local_history.py)
instead of per-day HTTP. ADDITIVE, dev-only.

It injects the local provider through the SUPPORTED DI path
(MarketDataService(price_asof=...)) by patching get_market_data_service, then runs the
target with runpy so the target's own code -- and its printed verdict -- is unchanged.
Prices are byte-identical to live fetching (the provider reuses the parent's point-in-
time math); this only changes WHERE the raw bars come from, not their values.

It also neutralizes the PRICE disk cache (backtest.cache.wrap_if_enabled -> passthrough)
because the local provider already serves everything from memory with no network -- so
the ~1e6-tiny-file disk cache would be pure overhead. The EARNINGS cache is untouched
(the target still runs WITHOUT --no-cache), so cached earnings are reused.

    BACKTEST_PRICE_SOURCE=eodhd BACKTEST_PRICE_ADJUSTMENT=split_only \
      venv/bin/python scripts/run_prefetched.py scripts/backtest_pead_short.py \
        --start 2015-01-01 --end 2021-12-31 --universe-file data/statarb_universe.txt \
        --json results/pead_short_primary_2015_2021.json
"""

from __future__ import annotations

import os
import runpy
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import backtest.cache as cachemod  # noqa: E402
import connectors.market_data as mdmod  # noqa: E402
from connectors.eodhd_local_history import LocalEODHDProvider  # noqa: E402


def main() -> None:
    if len(sys.argv) < 2:
        print("usage: run_prefetched.py <target_script.py> [args...]", file=sys.stderr)
        sys.exit(2)
    target = sys.argv[1]
    script_args = sys.argv[2:]

    local = LocalEODHDProvider(adjustment=os.getenv("BACKTEST_PRICE_ADJUSTMENT", "split_only"))
    svc = mdmod.MarketDataService(price_asof=local)
    orig_gms = mdmod.get_market_data_service
    orig_wrap = cachemod.wrap_if_enabled
    mdmod.get_market_data_service = lambda: svc  # scripts import this at load time
    # bypass the price disk cache: local provider is in-memory, no network to avoid
    cachemod.wrap_if_enabled = lambda provider, cache_dir=None, enabled=True: provider
    sys.argv = [target] + script_args
    try:
        runpy.run_path(target, run_name="__main__")
    finally:
        mdmod.get_market_data_service = orig_gms
        cachemod.wrap_if_enabled = orig_wrap
        sys.stderr.write(
            f"[run_prefetched] LocalEODHD full-history network fetches: {local.net_fetches}\n"
        )


if __name__ == "__main__":
    main()
