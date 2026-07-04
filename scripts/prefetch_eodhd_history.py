"""scripts/prefetch_eodhd_history.py -- explicit one-time warm of the EODHD full-
history disk cache (data/eodhd_raw_history/) for the replication universe + SPY.
ADDITIVE, dev-only. Network: ~2 calls per name (EOD + /splits). This is the ONLY
expensive fetch the replication needs; all per-day slices are served locally after.

    BACKTEST_PRICE_SOURCE=eodhd BACKTEST_PRICE_ADJUSTMENT=split_only \
      venv/bin/python scripts/prefetch_eodhd_history.py \
        --universe-file data/statarb_universe.txt
"""

from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from connectors.eodhd_local_history import LocalEODHDProvider  # noqa: E402
from statarb.universe import load_universe  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe-file", default="data/statarb_universe.txt")
    ap.add_argument("--sleep", type=float, default=0.02)
    args = ap.parse_args()

    prov = LocalEODHDProvider(adjustment="split_only")
    if not prov.api_key:
        print("ERROR: EODHD_API_KEY not set; aborting (no fabrication).", file=sys.stderr)
        sys.exit(2)

    names = load_universe(args.universe_file)
    syms = [n if "." in n else f"{n}.US" for n in names] + ["SPY.US"]
    ok = 0
    empty = []
    for i, sym in enumerate(syms, 1):
        prov._ensure(sym)
        ix = prov._idx.get(sym, {})
        n_eod = len(ix.get("eod_rows", []))
        if n_eod > 0:
            ok += 1
        else:
            empty.append(sym)
        if i % 50 == 0:
            print(
                f"  ...{i}/{len(syms)} (network fetches so far: {prov.net_fetches})",
                file=sys.stderr,
            )
        if args.sleep:
            time.sleep(args.sleep)
    print(
        f"Prefetched {ok}/{len(syms)} symbols with EOD history "
        f"| network full-history fetches: {prov.net_fetches} | empty: {len(empty)}"
    )
    if empty:
        print("empty (no EOD history, reported not guessed):", ", ".join(empty[:20]))


if __name__ == "__main__":
    main()
