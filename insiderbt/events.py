"""insiderbt/events.py -- cluster-buy EVENT builder over the CACHED SEC EDGAR quarterly ZIPs.

Reads the cache the preflight already populated (insiderbt.design.EDGAR_CACHE_DIR); NEVER
downloads. A missing quarter is a hard stop with a report, not a silent gap -- a hole in the
middle of the window would silently delete events and flatter the decay gate.

The parsing primitives are IMPORTED from scripts/preflight_insider_coverage.py rather than
re-implemented, so the signal here is definitionally the same one the preflight measured (same
DD-MON-YYYY parser, same free-text issuer-symbol handling, same Form-4-only / 4-A-excluded
scope, same '_oldN' ticker-marker handling). That module's helpers are pure and unit-tested.

The one thing the preflight does NOT expose is per-cluster DETAIL: its cluster_events() returns
only a count. cluster_event_details() below runs the SAME non-overlapping scan and additionally
emits the completing-buy filing dates, so an event date can be assigned. tests/test_insiderbt.py
asserts the two agree on counts over shared fixtures, which is what pins them together.
"""

from __future__ import annotations

import os
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from insiderbt.design import (
    CLUSTER_MIN_OWNERS,
    CLUSTER_WINDOW_DAYS,
    EDGAR_CACHE_DIR,
    WINDOW_END,
    WINDOW_START,
)

# Pure, unit-tested primitives shared with the preflight (read-only import; behavior identical).
from scripts.preflight_insider_coverage import (
    BUY_CODE,
    DOCTYPE_PRIMARY,
    NONDERIV_TRANS_TSV,
    PLAUSIBLE_TRANS_YEARS,
    REPORTINGOWNER_TSV,
    SUBMISSION_TSV,
    _read_tsv,
    build_symbol_index,
    normalize_symbols,
    parse_edgar_date,
    quarter_sort_key,
)


class MissingQuarter(Exception):
    """A quarter ZIP expected in the window is absent or unreadable -- stop and report."""


@dataclass(frozen=True)
class InsiderEvent:
    """One cluster-buy event. `event_date` is when the cluster became publicly knowable."""

    ticker: str
    event_date: date
    n_owners: int
    n_buys: int
    first_trans_date: date
    last_trans_date: date
    delisted_ever: bool

    @property
    def event_date_iso(self) -> str:
        return self.event_date.isoformat()


def cluster_event_details(buys, window_days: int = CLUSTER_WINDOW_DAYS,
                          min_owners: int = CLUSTER_MIN_OWNERS) -> list[dict]:
    """buys = [(trans_date, owner_id, filing_date), ...] for ONE issuer -> one dict per
    NON-OVERLAPPING cluster.

    Identical scan to the preflight's cluster_events(): sort by trans date, and from each
    position take the window [d, d+window_days]; if it holds >= min_owners DISTINCT owners it
    fires and scanning resumes AFTER the window, else advance one. The only addition is the
    detail payload.

    `event_date` = MAX filing date over the buys of the FIRST `min_owners` DISTINCT owners (see
    design.EVENT_DATE_RULE): the first moment the cluster is knowable to an outsider. A buy with
    no filing date cannot make a cluster knowable, so such a cluster is emitted with
    event_date=None and the caller drops + counts it (never guessed at).
    """
    ev = sorted(buys, key=lambda b: (b[0], str(b[1])))
    out: list[dict] = []
    i = 0
    while i < len(ev):
        start = ev[i][0]
        j = i
        owners: list = []
        owner_set: set = set()
        completing_j = None
        while j < len(ev) and (ev[j][0] - start).days <= window_days:
            if ev[j][1] not in owner_set:
                owner_set.add(ev[j][1])
                owners.append(ev[j][1])
                if len(owner_set) == min_owners and completing_j is None:
                    completing_j = j
            j += 1
        if len(owner_set) >= min_owners:
            first_owners = set(owners[:min_owners])
            quorum = [b for b in ev[i:j] if b[1] in first_owners]
            filings = [b[2] for b in quorum if b[2] is not None]
            window = ev[i:j]
            out.append({
                "event_date": max(filings) if len(filings) == len(quorum) and filings else None,
                "n_owners": len(owner_set),
                "n_buys": len(window),
                "first_trans_date": window[0][0],
                "last_trans_date": window[-1][0],
                "completing_index": completing_j,
            })
            i = j  # non-overlapping
        else:
            i += 1
    return out


def _quarters_in_window(cache_dir: str, start_iso: str, end_iso: str) -> list[str]:
    """Quarter labels covering [start, end], derived from the window -- NOT from what happens to
    be on disk, so a missing file is detectable rather than invisible."""
    sy, sq = int(start_iso[:4]), (int(start_iso[5:7]) - 1) // 3 + 1
    ey, eq = int(end_iso[:4]), (int(end_iso[5:7]) - 1) // 3 + 1
    out: list[str] = []
    y, q = sy, sq
    while (y, q) <= (ey, eq):
        out.append(f"{y}q{q}")
        q += 1
        if q > 4:
            y, q = y + 1, 1
    return out


def collect_pbuys(cache_dir: str = EDGAR_CACHE_DIR, start_iso: str = WINDOW_START,
                  end_iso: str = WINDOW_END, universe_codes=None) -> tuple[dict, dict]:
    """Stream the cached ZIPs -> ({universe_code: [(trans_date, owner_cik, filing_date)]}, stats).

    Only original Form 4s (DOCUMENT_TYPE '4'; 4/A amendments excluded, as in the preflight) and
    only TRANS_CODE 'P' non-derivative rows. Transaction dates outside PLAUSIBLE_TRANS_YEARS are
    dropped as filer typos and counted (the preflight found 891 of them).
    """
    sym_to_codes, _n_old = build_symbol_index(sorted(universe_codes or []))
    wanted = _quarters_in_window(cache_dir, start_iso, end_iso)
    missing = [q for q in wanted
               if not os.path.exists(os.path.join(cache_dir, f"{q}_form345.zip"))]
    if missing:
        raise MissingQuarter(
            f"{len(missing)} quarter ZIP(s) absent from {cache_dir}: {missing[:8]}"
            f"{'...' if len(missing) > 8 else ''}. The preflight cache is incomplete; refusing to "
            "run on a window with holes (missing quarters would delete events invisibly)."
        )

    buys: dict = defaultdict(list)
    stats = {"quarters": len(wanted), "form4_submissions": 0, "amendments_skipped": 0,
             "pbuy_rows": 0, "pbuy_rows_in_universe": 0, "dropped_bad_year": 0,
             "dropped_no_trans_date": 0, "unmapped_submissions": 0}

    for q in sorted(wanted, key=quarter_sort_key):
        path = os.path.join(cache_dir, f"{q}_form345.zip")
        try:
            zf = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, OSError) as e:
            raise MissingQuarter(f"{path} unreadable: {type(e).__name__}: {e}") from None
        with zf:
            subs: dict = {}
            for row in _read_tsv(zf, SUBMISSION_TSV):
                dt = (row.get("DOCUMENT_TYPE") or "").strip()
                if dt != DOCTYPE_PRIMARY:
                    if dt == "4/A":
                        stats["amendments_skipped"] += 1
                    continue
                stats["form4_submissions"] += 1
                codes: set = set()
                for sym in normalize_symbols(row.get("ISSUERTRADINGSYMBOL")):
                    codes |= sym_to_codes.get(sym, set())
                if not codes:
                    stats["unmapped_submissions"] += 1
                    continue
                subs[row["ACCESSION_NUMBER"]] = (
                    parse_edgar_date(row.get("FILING_DATE")), codes,
                )
            owners: dict = defaultdict(set)
            for row in _read_tsv(zf, REPORTINGOWNER_TSV):
                an = row.get("ACCESSION_NUMBER")
                if an in subs:
                    oc = (row.get("RPTOWNERCIK") or "").strip()
                    if oc:
                        owners[an].add(oc)
            for row in _read_tsv(zf, NONDERIV_TRANS_TSV):
                if (row.get("TRANS_CODE") or "").strip().upper() != BUY_CODE:
                    continue
                stats["pbuy_rows"] += 1
                hit = subs.get(row.get("ACCESSION_NUMBER"))
                if hit is None:
                    continue
                filing_date, codes = hit
                td = parse_edgar_date(row.get("TRANS_DATE"))
                if td is None:
                    stats["dropped_no_trans_date"] += 1
                    continue
                if not (PLAUSIBLE_TRANS_YEARS[0] <= td.year <= PLAUSIBLE_TRANS_YEARS[1]):
                    stats["dropped_bad_year"] += 1
                    continue
                stats["pbuy_rows_in_universe"] += 1
                for oc in (owners.get(row["ACCESSION_NUMBER"]) or {"UNKNOWN_OWNER"}):
                    for c in codes:
                        buys[c].append((td, oc, filing_date))
    return dict(buys), stats


def build_events(membership, delisted_ever: dict, cache_dir: str = EDGAR_CACHE_DIR,
                 start_iso: str = WINDOW_START, end_iso: str = WINDOW_END) -> tuple[list, dict]:
    """The full pipeline: cached ZIPs -> P-buys -> clusters -> PIT-gated InsiderEvents.

    Gates applied, each counted so none is invisible:
      * event_date must exist (all quorum buys carry a filing date);
      * event_date must fall inside [start, end];
      * the issuer must be a tier1+2 PIT member ON the event date (same gate as the preflight
        breadth series -- membership.is_member, no look-ahead).
    """
    codes = sorted(membership.all_names())
    buys, stats = collect_pbuys(cache_dir, start_iso, end_iso, universe_codes=codes)

    events: list[InsiderEvent] = []
    drops = {"no_event_date": 0, "event_date_out_of_window": 0, "not_pit_member": 0}
    n_clusters = 0
    for code, rows in buys.items():
        for c in cluster_event_details(rows):
            n_clusters += 1
            ed = c["event_date"]
            if ed is None:
                drops["no_event_date"] += 1
                continue
            if not (start_iso[:10] <= ed.isoformat() <= end_iso[:10]):
                drops["event_date_out_of_window"] += 1
                continue
            if not membership.is_member(code, ed.isoformat()):
                drops["not_pit_member"] += 1
                continue
            events.append(InsiderEvent(
                ticker=code, event_date=ed, n_owners=c["n_owners"], n_buys=c["n_buys"],
                first_trans_date=c["first_trans_date"], last_trans_date=c["last_trans_date"],
                delisted_ever=bool(delisted_ever.get(code)),
            ))
    events.sort(key=lambda e: (e.event_date, e.ticker))
    stats.update({"clusters_found": n_clusters, "events_kept": len(events), "dropped": drops})
    return events, stats
