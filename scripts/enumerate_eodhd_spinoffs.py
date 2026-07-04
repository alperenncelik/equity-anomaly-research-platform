"""scripts/enumerate_eodhd_spinoffs.py -- BEST-EFFORT enumeration of in-window
spinoff-like corporate actions for the replication universe, from the EODHD
/splits endpoint. Registration support tool for
results/replication_registration_2026-07.json (ruling R4 primary window).

Method (transparent, no fabrication):
  * For each universe name, fetch EODHD /splits over [start, end] (point-in-time
    to=end). Each event has ratio = new/old shares.
  * Classify by ratio ONLY (the endpoint does not label spinoffs):
      forward split   ratio >= 2.0            (e.g. 2:1 -> 2.0)
      reverse split   ratio <= 0.5            (e.g. 1:5 -> 0.2)
      spinoff-like    0.5 < ratio < 1.0       (a distribution-driven downward
                                               price adjustment, e.g. DHR->Veralto
                                               2023-10-02 ratio ~= 0.8865)
      other           1.0 <= ratio < 2.0      (ambiguous; reported, not flagged)
  * The classification is a HEURISTIC on the ratio; every raw event (date, ratio)
    is recorded so a reviewer can reclassify. Names with a fetch error are listed
    in fetch_errors and excluded from the OK set -- never guessed.

Usage (network; ~1 GET/name over the universe):
    venv/bin/python scripts/enumerate_eodhd_spinoffs.py \
        --universe-file data/statarb_universe.txt \
        --start 2015-01-01 --end 2021-12-31 \
        --json results/eodhd_universe_spinoffs_2015_2021.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from connectors.eodhd_connector import (  # noqa: E402
    PRICE_ADJ_SPLIT_ONLY,
    EODHDPriceProvider,
    _parse_split_ratio,
)

SPINOFF_LO = 0.5
SPINOFF_HI = 1.0


def classify_split(ratio: float) -> str:
    """Classify a split ratio (new/old) into a corporate-action bucket. Pure;
    unit-tested. See module docstring for the bands."""
    if ratio >= 2.0:
        return "forward_split"
    if ratio <= 0.5:
        return "reverse_split"
    if SPINOFF_LO < ratio < SPINOFF_HI:
        return "spinoff_like"
    return "other"


def _iso(d: str) -> date:
    return datetime.strptime(d, "%Y-%m-%d").date()


def load_universe(path: str) -> list[str]:
    out: list[str] = []
    with open(path) as fh:
        for line in fh:
            s = line.strip()
            if s and not s.startswith("#"):
                out.append(s.split()[0])
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe-file", default="data/statarb_universe.txt")
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--json", default="results/eodhd_universe_spinoffs_2015_2021.json")
    ap.add_argument("--sleep", type=float, default=0.05, help="politeness delay between names")
    args = ap.parse_args()

    tickers = load_universe(args.universe_file)
    start, end = _iso(args.start), _iso(args.end)
    prov = EODHDPriceProvider(adjustment=PRICE_ADJ_SPLIT_ONLY)
    if not prov.api_key:
        print("ERROR: EODHD_API_KEY not set; aborting (no fabrication).", file=sys.stderr)
        sys.exit(2)

    per_name: dict[str, list[dict]] = {}
    fetch_errors: dict[str, str] = {}
    spinoff_names: list[str] = []

    for i, tk in enumerate(tickers, 1):
        sym = tk if "." in tk else f"{tk}.US"
        url = (
            f"{prov.base_url}/splits/{sym}"
            f"?from={start.isoformat()}&to={end.isoformat()}"
            f"&api_token={prov.api_key}&fmt=json"
        )
        raw = prov._get_json(url, sym, "splits")
        if raw is None:
            fetch_errors[tk] = "fetch/non-json error (see log)"
        elif isinstance(raw, list):
            events: list[dict] = []
            for row in raw:
                ratio = _parse_split_ratio(row.get("split"))
                d = row.get("date")
                if ratio is None or not d:
                    continue
                events.append(
                    {
                        "date": str(d),
                        "ratio": ratio,
                        "split": row.get("split"),
                        "kind": classify_split(ratio),
                    }
                )
            per_name[tk] = events
            if any(e["kind"] == "spinoff_like" for e in events):
                spinoff_names.append(tk)
        else:
            fetch_errors[tk] = f"unexpected payload type {type(raw).__name__}"
        if i % 50 == 0:
            print(f"  ...{i}/{len(tickers)} names", file=sys.stderr)
        if args.sleep:
            time.sleep(args.sleep)

    out = {
        "enumerated_at": datetime.now(timezone.utc).isoformat(),
        "window": [args.start, args.end],
        "universe_file": args.universe_file,
        "n_names_requested": len(tickers),
        "n_names_ok": len(per_name),
        "classification_bands": {
            "forward_split": "ratio >= 2.0",
            "reverse_split": "ratio <= 0.5",
            "spinoff_like": "0.5 < ratio < 1.0",
            "other": "1.0 <= ratio < 2.0",
        },
        "spinoff_like_names": sorted(spinoff_names),
        "n_spinoff_like_names": len(spinoff_names),
        "fetch_errors": fetch_errors,
        "per_name_events": {k: v for k, v in per_name.items() if v},
        "notes": [
            "Best-effort. Classification is a ratio-only heuristic; raw events recorded for review.",
            "Names with a fetch error are excluded and listed in fetch_errors -- never guessed.",
            "Point-in-time: to=end bounds the /splits fetch.",
        ],
    }
    os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
    with open(args.json, "w") as fh:
        json.dump(out, fh, indent=1)
    print(
        f"Wrote {args.json}: {len(per_name)}/{len(tickers)} ok, "
        f"{len(spinoff_names)} spinoff-like, {len(fetch_errors)} errors."
    )


if __name__ == "__main__":
    main()
