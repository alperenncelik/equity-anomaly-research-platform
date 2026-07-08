"""scripts/refresh_live_universe.py -- regenerate the COMMITTED live GP universe file.

OFFLINE, read-only. Reads the dev-only pituniverse snapshots under data/universes
(which are NOT in the runtime image and are shadowed by the /app/data volume) and
writes universe/live_tier1_2.json -- a small, tracked, flat list of the CURRENT
tier1+2 member tickers that the LIVE GP book reads at runtime. This decouples the
live path from data/, which the container cannot see.

Run quarterly, after refreshing the pituniverse snapshots:
    python scripts/refresh_live_universe.py
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from qualfactor.params import UNIVERSE_SNAPSHOT_DIR, UNIVERSE_TIERS  # noqa: E402  frozen (offline)

DEFAULT_OUT = "universe/live_tier1_2.json"


def build(snapshot_dir: str, tiers) -> dict:
    """Flat tier1+2 member list from the LATEST snapshot file (parsed directly, so
    there is no effective-date ambiguity). Sorted, deduped; native JSON.

    Also embeds a `sectors` map (ticker -> GICS sector) captured from the snapshot
    members when they carry one, so the LIVE GP book needs NO sector fetch at runtime
    (the sector-neutral construction reads this seed). Names without a snapshot sector
    are simply absent from the map -- the runtime resolves them from the persistent
    live sector cache / a one-time fetch. No sector is fabricated."""
    snaps = sorted(glob.glob(os.path.join(snapshot_dir, "*.json")))
    if not snaps:
        raise SystemExit(f"no pituniverse snapshots in {snapshot_dir}")
    latest = snaps[-1]
    with open(latest) as f:
        d = json.load(f)
    tset = set(tiers)
    members = [m for m in d.get("members", []) if m.get("tier") in tset]
    tickers = sorted({m["code"] for m in members})
    sectors: dict[str, str] = {}
    for m in members:
        code = m.get("code")
        sec = m.get("sector") or m.get("gics_sector")
        if code and sec:
            sectors[str(code)] = str(sec)
    return {
        "as_of": d.get("quarter_end") or os.path.basename(latest).replace(".json", ""),
        "tiers": sorted(tset),
        "source": "pituniverse latest snapshot tier1+2 members",
        "n": len(tickers),
        "tickers": tickers,
        "sectors": sectors,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Regenerate the committed live GP universe file.")
    ap.add_argument("--snapshot-dir", default=UNIVERSE_SNAPSHOT_DIR)
    ap.add_argument("--out", default=DEFAULT_OUT)
    args = ap.parse_args(argv)

    payload = build(args.snapshot_dir, UNIVERSE_TIERS)
    # Non-destructive: keep a previously-committed sector for any current ticker the new
    # snapshot did not carry one for, so re-running never WIPES known sectors (the live
    # GP book seeds its sector-neutral construction from this map).
    try:
        with open(args.out) as f:
            prev_sectors = json.load(f).get("sectors", {}) or {}
    except (OSError, ValueError):
        prev_sectors = {}
    for t in payload["tickers"]:
        if not payload["sectors"].get(t) and prev_sectors.get(t):
            payload["sectors"][t] = prev_sectors[t]

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(payload, f, indent=1)
        f.write("\n")
    print(
        f"wrote {args.out}: {payload['n']} tier{payload['tiers']} tickers "
        f"({len(payload['sectors'])} with sectors) as_of {payload['as_of']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
