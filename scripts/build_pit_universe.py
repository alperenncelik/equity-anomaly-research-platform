"""scripts/build_pit_universe.py -- PIT investable-universe build (registered:
results/pit_universe_build_registration_2026-07.json). Two phases:

  Phase A (network, resumable): fetch EODHD bulk EOD for every trading day in the window
    (/eod-bulk-last-day/US?date=D) and cache a COMPACT gz of {code: [close, volume]} for
    US common-stock codes only -> data/eodhd_bulk_eod/{date}.json.gz. Parallel; skips
    already-cached days (kill-safe).
  Phase B (pure, local): stream days in order through a rolling DV_WINDOW-market-day window
    and, at each calendar quarter end, rank via pituniverse.builder (recency enforced: a
    name needs data across the trailing window, so stale-delisted names never rank on old
    volume). Writes data/universes/{Q}.json + results/universe_manifest.json.

Dollar volume = RAW close x RAW volume (no split adjustment; no /splits calls). No
fabrication: a name absent from the trailing window is excluded, never guessed.

    BACKTEST_PRICE_SOURCE=eodhd venv/bin/python scripts/build_pit_universe.py \
        --start-year 2015 --end 2026-06-30
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import statistics
import sys
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pituniverse.builder import (  # noqa: E402
    build_snapshot,
    include_symbol,
    manifest_row,
    next_quarter_start,
    passes_price_sanity,
    price_lookup_from_window,
    quarter_ends,
    rank_and_tier,
    write_manifest,
    write_snapshot,
)
from pituniverse.params import DV_WINDOW, MIN_TRADING_DAYS, SNAPSHOT_DIR  # noqa: E402

BASE = "https://eodhd.com/api"
BULK_CACHE = "data/eodhd_bulk_eod"
SYMBOLS_CACHE = "data/eodhd_symbols_us.json"
SYMBOLS_FULL = "data/eodhd_symbols_us_full.json"
PERNAME_CACHE = "data/eodhd_pername_eod"


class QuotaExceeded(Exception):
    """Raised on HTTP 402/429 so the run stops immediately (constraint: no quota burn)."""


def _get(url: str, params: dict):
    p = dict(params)
    p["api_token"] = os.getenv("EODHD_API_KEY", "")
    p["fmt"] = "json"
    r = requests.get(url, params=p, timeout=120)
    r.raise_for_status()
    return r.json()


def load_common_codes() -> dict:
    """{code: delisted_bool} for US common stocks (active + delisted), cached."""
    if os.path.exists(SYMBOLS_CACHE):
        with open(SYMBOLS_CACHE) as fh:
            return json.load(fh)
    active = _get(f"{BASE}/exchange-symbol-list/US", {})
    delisted = _get(f"{BASE}/exchange-symbol-list/US", {"delisted": "1"})

    def commons(rows):
        return {
            str(r.get("Code"))
            for r in rows
            if isinstance(r, dict) and str(r.get("Type") or "").strip().lower() == "common stock"
        }

    a, d = commons(active), commons(delisted)
    codes = {c: (c not in a) for c in (a | d)}  # delisted iff in delisted-list and not active
    os.makedirs(os.path.dirname(SYMBOLS_CACHE) or ".", exist_ok=True)
    with open(SYMBOLS_CACHE, "w") as fh:
        json.dump(codes, fh)
    return codes


def trading_days(start: str, end: str) -> list[str]:
    """Trading-day calendar from SPY EOD (cached)."""
    cal = os.path.join(BULK_CACHE, "_spy_calendar.json")
    if os.path.exists(cal):
        with open(cal) as fh:
            return json.load(fh)
    rows = _get(f"{BASE}/eod/SPY.US", {"from": start, "to": end, "order": "a"})
    days = [r["date"] for r in rows if r.get("date")]
    os.makedirs(BULK_CACHE, exist_ok=True)
    with open(cal, "w") as fh:
        json.dump(days, fh)
    return days


def _bulk_path(d: str) -> str:
    return os.path.join(BULK_CACHE, f"{d}.json.gz")


def fetch_bulk_day(d: str, common: dict) -> int:
    """Fetch + cache compact {code:[close,volume]} for common codes on date d. Returns rows
    written; 0 if already cached (skipped)."""
    path = _bulk_path(d)
    if os.path.exists(path):
        return 0
    rows = _get(f"{BASE}/eod-bulk-last-day/US", {"date": d})
    compact = {}
    if isinstance(rows, list):
        for r in rows:
            c = r.get("code")
            if c in common and r.get("close") is not None and r.get("volume") is not None:
                compact[c] = [float(r["close"]), float(r["volume"])]
    os.makedirs(BULK_CACHE, exist_ok=True)
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt") as fh:
        json.dump(compact, fh)
    os.replace(tmp, path)
    return len(compact)


def load_bulk_day(d: str) -> dict:
    with gzip.open(_bulk_path(d), "rt") as fh:
        raw = json.load(fh)
    return {c: {"close": cv[0], "volume": cv[1]} for c, cv in raw.items()}


# ── per-name /eod method (metadata-filtered, USD-clean) ──────────────────────


# Foreign / ADR name markers (ruling B): exclude foreign-primary US listings we CAN identify
# from free metadata. Note: US-registered ADRs of foreign firms (BABA/DCM-type: US ISIN,
# "Common Stock", Country=USA, and even fundamentals CountryISO=US) are NOT distinguishable
# here and may remain -- disclosed.
_ADR_NAME = re.compile(r"\b(ADR|ADS|ADRS|SPONSORED|PLC)\b", re.IGNORECASE)
# Curated exclusion of US-ISIN foreign ADRs NOT catchable by markers (extensible per scope).
# DCM = NTT Docomo (Japan): US-listed ADR, US ISIN, name has no marker; delisted Dec 2020 yet
# EODHD carries phantom 2021 data ranking it #1. Broader Chinese/EU ADRs (BABA/PDD/NIO) are
# indistinguishable in free metadata and are NOT auto-excluded here.
KNOWN_FOREIGN_ADRS = frozenset({"DCM"})


def _is_foreign_or_adr(row: dict) -> bool:
    isin = row.get("Isin")
    if isin and not str(isin).startswith("US"):
        return True  # foreign-registered security (e.g. KDC = Canadian ISIN)
    return bool(_ADR_NAME.search(str(row.get("Name") or "")))  # SBER 'ADR', HSBA 'PLC', JD 'Adr'


def filtered_codes(exclude_adr: bool = True) -> dict:
    """{code: {"delisted": bool, "has_isin": bool}} for the USD-clean/US-primary universe
    (ruling A: common stock on a major US exchange; '_old' duplicates dropped). With
    exclude_adr (ruling B), also drop foreign-ISIN and name-marked ADR/foreign listings."""
    with open(SYMBOLS_FULL) as fh:
        meta = json.load(fh)
    out = {}
    for code, row in meta.items():
        if str(code).endswith("_old"):
            continue  # EODHD superseded/reused ticker with phantom mis-dated data
        if not include_symbol(row):
            continue
        if exclude_adr and (_is_foreign_or_adr(row) or code in KNOWN_FOREIGN_ADRS):
            continue
        out[code] = {"delisted": bool(row.get("delisted")), "has_isin": bool(row.get("Isin"))}
    return out


def _pername_path(code: str) -> str:
    safe = str(code).replace("/", "_").replace(os.sep, "_")
    return os.path.join(PERNAME_CACHE, f"{safe}.json.gz")


def fetch_pername(code: str, start: str, end: str) -> int:
    """Fetch + cache one name's [start,end] EOD as compact [[date,close,volume],...]. Returns
    1 if a network call was made, 0 if already cached. 402/429 -> QuotaExceeded (stop);
    404 -> cached empty (symbol not found, reported not guessed)."""
    path = _pername_path(code)
    if os.path.exists(path):
        return 0
    rows = None
    for attempt in range(4):  # tolerate transient DNS/connection blips; 402/429 still stops
        try:
            rows = _get(f"{BASE}/eod/{code}.US", {"from": start, "to": end, "order": "a"})
            break
        except requests.HTTPError as e:
            code_st = getattr(e.response, "status_code", None)
            if code_st in (402, 429):
                raise QuotaExceeded(f"{code}: HTTP {code_st}") from e
            if code_st == 404:
                rows = []
                break
            raise
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 3:
                # persistent transient failure on ONE name: skip (uncached -> a re-run
                # retries it) rather than crash the whole build. Reported, never guessed.
                print(f"  SKIP {code}: transient network error after retries", file=sys.stderr)
                return 0
            time.sleep(1.0 * (attempt + 1))
    compact = [
        [r["date"], float(r["close"]), float(r["volume"])]
        for r in (rows if isinstance(rows, list) else [])
        if isinstance(r, dict) and r.get("close") is not None and r.get("volume") is not None
    ]
    os.makedirs(PERNAME_CACHE, exist_ok=True)
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt") as fh:
        json.dump(compact, fh)
    os.replace(tmp, path)
    return 1


def run_pername(args) -> None:
    codes = filtered_codes()
    print(f"filtered universe (common + major US exchange): {len(codes)}", file=sys.stderr)
    start, end = f"{args.start_year}-01-01", args.end

    # -- Phase A: parallel resumable per-name fetch, STOP on quota ---------------
    if not args.no_fetch:
        todo = [c for c in codes if not os.path.exists(_pername_path(c))]
        est = len(todo)
        print(
            f"Phase A (per-name /eod): {est} to fetch ({len(codes) - est} cached)", file=sys.stderr
        )
        calls = 0
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(fetch_pername, c, start, end): c for c in todo}
            try:
                for f in as_completed(futs):
                    calls += f.result()
                    if calls and calls % 500 == 0:
                        print(f"  fetched {calls}/{est}", file=sys.stderr)
            except QuotaExceeded as e:
                print(
                    f"  QUOTA EXCEEDED -> STOPPING IMMEDIATELY ({e}). Cache preserved; "
                    f"re-run to resume.",
                    file=sys.stderr,
                )
                ex.shutdown(cancel_futures=True)
                sys.exit(3)
        print(f"Phase A complete: {calls} network calls this run.", file=sys.stderr)
        if args.fetch_only:
            return

    # -- Phase B: memory-bounded streaming build (pure/local) -------------------
    days = trading_days(start, end)
    windows = {}  # quarter_end -> set of the DV_WINDOW market days ending at Q
    for qe in quarter_ends(args.start_year, args.end):
        elig = [d for d in days if d <= qe]
        if len(elig) >= DV_WINDOW:
            windows[qe] = set(elig[-DV_WINDOW:])
    per_quarter: dict = {qe: [] for qe in windows}
    n_seen = 0
    for code, info in codes.items():
        path = _pername_path(code)
        if not os.path.exists(path):
            continue
        with gzip.open(path, "rt") as fh:
            bars = json.load(fh)
        bydate = {b[0]: (b[1], b[2]) for b in bars}
        n_seen += 1
        for qe, window in windows.items():
            present = [d for d in window if d in bydate]
            if len(present) < MIN_TRADING_DAYS:
                continue  # recency + attendance (window is exactly DV_WINDOW days)
            dv = statistics.median(bydate[d][0] * bydate[d][1] for d in present)
            mclose = statistics.median(bydate[d][0] for d in present)
            if not passes_price_sanity(mclose, info["has_isin"]):
                continue
            per_quarter[qe].append((code, float(dv), info["delisted"]))
    print(f"Phase B: processed {n_seen} cached names", file=sys.stderr)

    rows_out, prev = [], None
    for qe in sorted(windows):
        members = rank_and_tier(per_quarter[qe])
        snap = {
            "quarter_end": qe,
            "effective_for_quarter_start": next_quarter_start(qe),
            "n_candidates_ranked": len(members),
            "members": members,
        }
        write_snapshot(snap, SNAPSHOT_DIR)
        rows_out.append(manifest_row(snap, prev))
        prev = snap
        m = rows_out[-1]
        print(
            f"  {qe}: ranked={m['n_ranked']} tiers={m['counts_per_tier']} "
            f"delisted={m['n_delisted_included']} top={m['top10_by_rank'][:3]}",
            file=sys.stderr,
        )

    meta = {
        "status": "BUILT",
        "method": "per-name /eod; dollar volume = raw close x raw volume; trailing "
        f"{DV_WINDOW}-market-day window (recency-enforced); ruling-A (common + major US "
        "exchange, no-ISIN price guard, '_old' excluded) + ruling-B foreign-ADR exclusion "
        "(foreign ISIN / name markers ADR|ADS|PLC|Sponsored + curated DCM)",
        "known_residual": "US-registered ADRs of foreign firms (BABA/PDD/NIO-class: US ISIN, "
        "Common Stock, Country=USA, fundamentals CountryISO=US) are indistinguishable in EODHD "
        "free metadata and remain; they do not appear in top-10 fingerprints. Extending the "
        "curated list is a research-scope choice.",
        "registration": "results/pit_universe_build_registration_2026-07.json",
        "built_window": [start, args.end],
        "n_universe_codes": len(codes),
        "n_trading_days": len(days),
    }
    write_manifest(rows_out, meta, args.manifest)
    print(f"Wrote {len(rows_out)} quarter snapshots + {args.manifest}", file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start-year", type=int, default=2015)
    ap.add_argument("--end", default="2026-06-30")
    ap.add_argument("--method", choices=("pername", "bulk"), default="pername")
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--fetch-only", action="store_true", help="Phase A only (warm the cache)")
    ap.add_argument("--no-fetch", action="store_true", help="skip Phase A; build from cache only")
    ap.add_argument("--manifest", default="results/universe_manifest.json")
    args = ap.parse_args()

    if not args.no_fetch and not os.getenv("EODHD_API_KEY"):
        print("ERROR: EODHD_API_KEY not set; aborting.", file=sys.stderr)
        sys.exit(2)

    if args.method == "pername":
        run_pername(args)
        return

    common = load_common_codes()
    print(f"common-stock codes (active+delisted): {len(common)}", file=sys.stderr)
    days = trading_days(f"{args.start_year}-01-01", args.end)
    print(f"trading days {days[0]}..{days[-1]}: {len(days)}", file=sys.stderr)

    # -- Phase A: parallel resumable fetch --------------------------------------
    if not args.no_fetch:
        todo = [d for d in days if not os.path.exists(_bulk_path(d))]
        print(f"Phase A: {len(todo)} to fetch ({len(days) - len(todo)} cached)", file=sys.stderr)
        done = 0
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(fetch_bulk_day, d, common): d for d in todo}
            for f in as_completed(futs):
                d = futs[f]
                try:
                    f.result()
                except Exception as e:
                    print(f"  FETCH FAIL {d}: {type(e).__name__} {str(e)[:120]}", file=sys.stderr)
                    raise
                done += 1
                if done % 100 == 0:
                    print(f"  fetched {done}/{len(todo)}", file=sys.stderr)
        print("Phase A complete.", file=sys.stderr)
        if args.fetch_only:
            return
    else:
        cached = sum(1 for d in days if os.path.exists(_bulk_path(d)))
        print(f"Phase A skipped (--no-fetch): {cached}/{len(days)} days cached", file=sys.stderr)

    # -- Phase B: streaming build (pure/local) ----------------------------------
    qends = quarter_ends(args.start_year, args.end)
    # trigger day for each quarter end = last trading day <= quarter_end
    trigger = {}
    for qe in qends:
        elig = [d for d in days if d <= qe]
        if elig:
            trigger[elig[-1]] = qe

    window: deque = deque(maxlen=DV_WINDOW)
    rows_out = []
    prev_snapshot = None
    for d in days:
        if not os.path.exists(_bulk_path(d)):
            continue  # uncached day (partial cache); skip -- window holds last DV_WINDOW cached
        window.append((d, load_bulk_day(d)))
        if d in trigger and len(window) == DV_WINDOW:
            qe = trigger[d]
            codes_in_window = set()
            for _dd, day in window:
                codes_in_window.update(day.keys())
            symbol_rows = [
                {"Code": c, "Type": "Common Stock", "delisted": bool(common.get(c, False))}
                for c in codes_in_window
            ]
            snap = build_snapshot(qe, symbol_rows, price_lookup_from_window(list(window)))
            write_snapshot(snap, SNAPSHOT_DIR)
            rows_out.append(manifest_row(snap, prev_snapshot))
            prev_snapshot = snap
            m = rows_out[-1]
            print(
                f"  {qe}: ranked={m['n_ranked']} tiers={m['counts_per_tier']} "
                f"delisted={m['n_delisted_included']} top1={m['top10_by_rank'][:3]}",
                file=sys.stderr,
            )

    meta = {
        "status": "BUILT",
        "built_window": [f"{args.start_year}-01-01", args.end],
        "method": "eodhd_bulk_eod_by_day; dollar volume = raw close x raw volume; trailing "
        f"{DV_WINDOW}-market-day window (recency-enforced)",
        "registration": "results/pit_universe_build_registration_2026-07.json",
        "membership_rule": "pituniverse/params.py",
        "n_common_codes": len(common),
        "n_trading_days": len(days),
    }
    write_manifest(rows_out, meta, args.manifest)
    print(f"Wrote {len(rows_out)} quarter snapshots + manifest.", file=sys.stderr)


if __name__ == "__main__":
    main()
