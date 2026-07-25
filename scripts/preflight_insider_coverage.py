"""scripts/preflight_insider_coverage.py -- READ-ONLY, OFF-LEDGER coverage preflight for SEC
Form-4 insider transactions across the PIT tier1+2 universe, sourced from SEC EDGAR's own bulk
quarterly "Insider Transactions Data Sets" (DERA / structured data).

WHY THIS SOURCE. The entitlement audit (results/eodhd_entitlement_audit.json, commit 1f08bd6)
found insider Form-4 data entitled on EODHD. A follow-up EODHD preflight was ABANDONED for two
reasons, both recorded here so the pivot is auditable:
  (a) EODHD's rich /sec-filings/{symbol}/form4 feed returns 404 for EVERY delisted name -- the
      feed is SURVIVORSHIP-BIASED AT THE SOURCE, which is disqualifying for our survivorship-free
      PIT methodology (the whole point of pituniverse arm S).
  (b) Full pagination of the universe needed ~12k calls against a shared daily quota.
SEC EDGAR bulk data has neither problem: delisted issuers are present (a 2016 filing by a company
that died in 2018 is still in the 2016 ZIP), there is no API quota, and it is free.

WHAT THIS IS. A COVERAGE PREFLIGHT ONLY -- descriptive measurement of whether open-market insider
BUYING has enough coverage, breadth and density to justify building a signal later. No signal
construction, no returns, no backtest, no verdict beyond the two pre-declared floors below.
EXPLORATORY / OFF-LEDGER: this does not touch results/test_ledger.json (still N=12) and creates no
params.py. It is not a registered family test.

DEFINITIONS (implemented exactly as stated):
  * P-code    -- the open-market PURCHASE transaction code in Form-4 NON-DERIVATIVE transactions.
                 Only P-code buys carry the hypothesized information signal; sales (S), grants
                 (A), option exercises (M) and tax withholding (F) are liquidity/compensation
                 mechanics, not conviction. P is expected to be a small minority of all rows.
  * Cluster   -- >= 2 DISTINCT reporting owners (by owner CIK), each with >= 1 P-code buy in the
      event      SAME issuer within a CLUSTER_WINDOW_DAYS window. Counted NON-OVERLAPPING per
                 issuer: once a window fires, scanning resumes after it.
  * PIT gap   -- FILING_DATE - TRANS_DATE in days: the delay before the trade becomes public. We
                 would trade on FILING_DATE, so this lag is part of any future signal design.
                 A negative gap (filed before the trade) is a DATA BUG and is flagged, not fixed.

PRE-DECLARED FLOORS (fixed BEFORE the run; echoed into the JSON; never tuned to the data):
  * breadth_floor = median >= 25 distinct tier1+2 names per month with >= 1 P-code buy, 2015-2026.
                    Below this a monthly cross-section is infeasible at our scale.
  * cluster_floor = >= 150 non-overlapping cluster events over 2015-2026. Below this a
                    walk-forward event study has too few events.

FRESHNESS (informational, no probing). The quarterly data sets are published AFTER the quarter
ends, so this source is for BACKTESTS. A live leg would read EDGAR's real-time daily index /
full-text search feeds instead (also free). Separately, because a Form 4 for a late-quarter trade
is often filed in the NEXT quarter, the final month(s) of the window are undercounted by filing
lag -- a DOWNWARD bias, so it can only make the floor verdicts more conservative, never flatter.

    python scripts/preflight_insider_coverage.py
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import subprocess
import sys
import time
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime, timezone

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pituniverse.membership import load_tiers  # noqa: E402
from pituniverse.params import SNAPSHOT_DIR  # noqa: E402

# -- source / output -----------------------------------------------------------------------
DERA_PAGE = "https://www.sec.gov/dera/data/form-345"
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
CACHE_DIR = "data/edgar_form345_cache"  # under data/ -> already gitignored by "data/*"
OUT_PATH = "results/insider_coverage_preflight.json"
REPRODUCE = "python scripts/preflight_insider_coverage.py"

# SEC etiquette: a real User-Agent with a contact address, sequential fetches, small sleep.
USER_AGENT = "equity-anomaly-research-platform insider-coverage-preflight (alperen.clik@icloud.com)"
SLEEP_SECONDS = 0.4
HTTP_TIMEOUT = 300

# -- study window / universe (fixed) -------------------------------------------------------
TIERS = (1, 2)
START_QUARTER = "2015q1"
STUDY_START_MONTH = "2015-01"

# -- pre-declared floors (fixed BEFORE the run; see module docstring) -----------------------
BREADTH_FLOOR = 25
CLUSTER_FLOOR = 150
CLUSTER_WINDOW_DAYS = 30

# -- schema constants (VERIFIED against the data set's own README inside the ZIP) -----------
# SUBMISSION.tsv           ACCESSION_NUMBER FILING_DATE PERIOD_OF_REPORT DOCUMENT_TYPE
#                          ISSUERCIK ISSUERNAME ISSUERTRADINGSYMBOL ...
# REPORTINGOWNER.tsv       ACCESSION_NUMBER RPTOWNERCIK RPTOWNERNAME ...
# NONDERIV_TRANS.tsv       ACCESSION_NUMBER TRANS_DATE TRANS_CODE TRANS_SHARES
#                          TRANS_PRICEPERSHARE TRANS_ACQUIRED_DISP_CD DIRECT_INDIRECT_OWNERSHIP ...
# Dates are DD-MON-YYYY. There is NO acceptance-datetime column in either vintage inspected
# (2015q1, 2026q2) -- FILING_DATE is the only public-availability anchor the data set provides.
SUBMISSION_TSV = "SUBMISSION.tsv"
REPORTINGOWNER_TSV = "REPORTINGOWNER.tsv"
NONDERIV_TRANS_TSV = "NONDERIV_TRANS.tsv"
# Headline restricted to original Form 4s. Amendments (4/A) restate an earlier filing; counting
# them would double-count a buy. Their volume is reported separately, never silently dropped.
DOCTYPE_PRIMARY = "4"
DOCTYPE_AMENDMENT = "4/A"
BUY_CODE = "P"
# Real EDGAR filings contain TRANS_DATE years far outside the filing quarter: two-digit years
# that parse to year 15/23/25 AD, future dates, and decades-old dates. Some are plainly typos;
# others may be genuine delinquent filings of an old trade. We do NOT try to tell them apart and
# we never repair them (that would invent a date the filing does not contain) -- they are counted
# and reported, and the breadth/cluster window clip keeps them out of the headline numbers.
PLAUSIBLE_TRANS_YEARS = (2014, 2027)

_MONTHS = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}
_OLD_SUFFIX = re.compile(r"_old\d*$", re.IGNORECASE)


# == PURE HELPERS (unit-tested in tests/test_insider_preflight.py; no I/O, no network) ======
def parse_edgar_date(raw) -> date | None:
    """'31-MAR-2015' -> date(2015, 3, 31). Returns None for empty/unparseable input.

    The SEC data sets use DD-MON-YYYY, not ISO. ISO is accepted as a fallback so the helper
    stays usable if a future vintage changes format.
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    parts = s.split("-")
    if len(parts) == 3 and parts[1].upper() in _MONTHS:
        try:
            return date(int(parts[2]), _MONTHS[parts[1].upper()], int(parts[0]))
        except ValueError:
            return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def normalize_symbols(raw) -> list[str]:
    """ISSUERTRADINGSYMBOL -> list of clean upper-case tickers.

    The field is free text and genuinely messy in the real data: 'GEF, GEF-B' (two symbols),
    'NTIP-NYSE' / 'PCG-PREF' (exchange or class decoration), 'NONE', '', 'N/A'. We split on
    commas/semicolons/whitespace and drop obvious non-tickers. Decorated forms are kept AS-IS
    (no truncation): inventing 'PCG' from 'PCG-PREF' would fabricate a mapping.
    """
    if raw is None:
        return []
    out: list[str] = []
    for tok in re.split(r"[,;/\s]+", str(raw).strip().upper()):
        tok = tok.strip()
        if not tok or tok in {"NONE", "N/A", "NA", "-", "--"}:
            continue
        if not re.fullmatch(r"[A-Z0-9.\-]{1,20}", tok):
            continue
        out.append(tok)
    return out


def universe_base_code(code: str) -> str:
    """Strip EODHD's superseded-ticker marker: 'LB_old1' -> 'LB', 'WOLF_old2' -> 'WOLF'.

    DISCLOSED APPROXIMATION: two different companies can share a ticker at different times
    (that is exactly what the _old marker records). We disambiguate by the PIT membership gate
    on the transaction date, not by issuer CIK -- our universe snapshots carry no CIK. A
    residual mis-attribution is possible where a reused ticker's two episodes overlap a
    membership window; the count of affected codes is reported.
    """
    return _OLD_SUFFIX.sub("", str(code)).upper()


def month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def month_range(start_ym: str, end_ym: str) -> list[str]:
    """Inclusive 'YYYY-MM' sequence. Empty when end precedes start."""
    out: list[str] = []
    y, m = int(start_ym[:4]), int(start_ym[5:7])
    ey, em = int(end_ym[:4]), int(end_ym[5:7])
    while (y, m) <= (ey, em):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def quantiles(xs, qs=(0.25, 0.5, 0.75, 0.9)) -> dict:
    """Nearest-rank quantiles. Returns {'n': 0, 'pNN': None, ...} for an empty input."""
    s = sorted(x for x in xs if x is not None)
    if not s:
        return {"n": 0, **{f"p{int(q * 100)}": None for q in qs}}
    out = {"n": len(s)}
    for q in qs:
        idx = min(len(s) - 1, max(0, int(math.ceil(q * len(s))) - 1))
        out[f"p{int(q * 100)}"] = s[idx]
    return out


def quantiles_from_histogram(hist, qs=(0.25, 0.5, 0.75, 0.9)) -> dict:
    """Same nearest-rank quantiles over a {value: count} histogram.

    PIT gaps run to millions of rows across 46 quarters; holding them as a list costs hundreds
    of MB for no benefit, since the values are small integers. This is the identical statistic
    computed from counts.
    """
    total = sum(hist.values())
    if total == 0:
        return {"n": 0, **{f"p{int(q * 100)}": None for q in qs}}
    keys = sorted(hist)
    out = {"n": total}
    for q in qs:
        target = max(1, int(math.ceil(q * total)))
        seen = 0
        pick = keys[-1]
        for k in keys:
            seen += hist[k]
            if seen >= target:
                pick = k
                break
        out[f"p{int(q * 100)}"] = pick
    return out


def first_populated_month(membership, months) -> str | None:
    """First month in `months` whose PIT universe is non-empty.

    The snapshots only take effect from the first quarter end onward; before that the universe
    has NO members, so a zero-breadth month there would measure our snapshot start rather than
    the data. Clipping the window to the populated range keeps the median honest.
    """
    for ym in months:
        if membership.members_on(f"{ym}-01"):
            return ym
    return None


def monthly_breadth_series(name_month_pairs, months) -> list[int]:
    """(name, 'YYYY-MM') pairs -> count of DISTINCT names per month, over `months` in order.

    Months with no qualifying name contribute 0 -- they are real zeros, not gaps, so they must
    stay in the series that feeds the median.
    """
    by_month: dict[str, set] = defaultdict(set)
    for name, ym in name_month_pairs:
        by_month[ym].add(name)
    return [len(by_month.get(ym, ())) for ym in months]


def cluster_events(events, window_days: int = CLUSTER_WINDOW_DAYS) -> int:
    """events = [(date, owner_id), ...] of P-buys for ONE issuer -> count of NON-OVERLAPPING
    windows containing P-buys from >= 2 DISTINCT owners.

    Scan forward from each event; if the window starting there holds >= 2 distinct owners it
    fires and scanning resumes AFTER the window (non-overlapping). Otherwise advance by one.
    """
    ev = sorted(events, key=lambda e: (e[0], str(e[1])))
    n = 0
    i = 0
    while i < len(ev):
        start = ev[i][0]
        owners = set()
        j = i
        while j < len(ev) and (ev[j][0] - start).days <= window_days:
            owners.add(ev[j][1])
            j += 1
        if len(owners) >= 2:
            n += 1
            i = j
        else:
            i += 1
    return n


def pit_gap_days(filing_date: date | None, trans_date: date | None) -> int | None:
    """FILING_DATE - TRANS_DATE in days, or None if either side is missing."""
    if filing_date is None or trans_date is None:
        return None
    return (filing_date - trans_date).days


def quarter_sort_key(q: str) -> tuple[int, int]:
    """'2015q1' -> (2015, 1); used to order and window the discovered ZIP list."""
    m = re.fullmatch(r"(\d{4})q([1-4])", str(q).strip().lower())
    if not m:
        raise ValueError(f"not a quarter label: {q!r}")
    return int(m.group(1)), int(m.group(2))


# == I/O: discovery + download ==============================================================
def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept-Encoding": "gzip, deflate"})
    return s


def discover_quarter_zips(sess) -> tuple[dict, dict]:
    """Scrape the DERA page for quarterly ZIP URLs. Returns ({quarter: url}, status).

    The URLs are DISCOVERED, never constructed: the path prefix genuinely differs across
    vintages (older quarters under /files/structureddata/, the newest under
    /files/datastandardsinnovation/). If the page does not yield quarter ZIPs we STOP and
    report -- no scraping of alternative sources.
    """
    status = {"page": DERA_PAGE}
    try:
        r = sess.get(DERA_PAGE, timeout=HTTP_TIMEOUT, allow_redirects=True)
    except requests.RequestException as e:
        status.update({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})
        return {}, status
    status["http_status"] = r.status_code
    status["final_url"] = r.url
    if r.status_code != 200:
        status["ok"] = False
        status["error"] = f"DERA page returned HTTP {r.status_code}"
        return {}, status
    found: dict[str, str] = {}
    for href in re.findall(r'href="([^"]+\.zip)"', r.text, re.I):
        m = re.search(r"(\d{4}q[1-4])_form345\.zip$", href, re.I)
        if not m:
            continue
        url = href if href.startswith("http") else "https://www.sec.gov" + href
        found[m.group(1).lower()] = url
    status["ok"] = bool(found)
    status["n_quarter_zips_on_page"] = len(found)
    if not found:
        status["error"] = ("no *_form345.zip quarter links found on the DERA page -- layout may "
                           "have changed; STOPPING rather than scraping an alternative source")
    return found, status


def download_zip(sess, url: str, dest: str) -> dict:
    """Resume-safe download: an existing, openable ZIP is kept and reported as cached."""
    if os.path.exists(dest):
        try:
            with zipfile.ZipFile(dest) as z:
                z.namelist()
            return {"status": "cached", "bytes": os.path.getsize(dest)}
        except zipfile.BadZipFile:
            os.remove(dest)  # corrupt partial from an earlier run; re-fetch
    try:
        r = sess.get(url, timeout=HTTP_TIMEOUT)
    except requests.RequestException as e:
        return {"status": "download_failed", "error": f"{type(e).__name__}: {str(e)[:200]}"}
    if r.status_code != 200:
        return {"status": "download_failed", "error": f"HTTP {r.status_code}"}
    tmp = dest + ".part"
    with open(tmp, "wb") as fh:
        fh.write(r.content)
    try:
        with zipfile.ZipFile(tmp) as z:
            z.namelist()
    except zipfile.BadZipFile:
        os.remove(tmp)
        return {"status": "download_failed", "error": "downloaded file is not a valid ZIP"}
    os.replace(tmp, dest)
    return {"status": "downloaded", "bytes": os.path.getsize(dest)}


def _read_tsv(zf: zipfile.ZipFile, member: str):
    """Stream a SEC TSV as dicts. QUOTE_NONE: these files are tab-delimited and NOT quoted;
    free-text columns (REMARKS, titles) contain bare double quotes that the default dialect
    would swallow, silently merging rows."""
    with zf.open(member) as fh:
        text = io.TextIOWrapper(fh, encoding="utf-8", errors="replace", newline="")
        reader = csv.reader(text, delimiter="\t", quoting=csv.QUOTE_NONE)
        try:
            header = next(reader)
        except StopIteration:
            return
        idx = {name: i for i, name in enumerate(header)}
        for row in reader:
            if not row:
                continue
            yield {name: (row[i] if i < len(row) else "") for name, i in idx.items()}


# == aggregation ============================================================================
NEEDED_TX_FIELDS = ("TRANS_DATE", "TRANS_CODE", "TRANS_SHARES", "TRANS_PRICEPERSHARE",
                    "TRANS_ACQUIRED_DISP_CD", "DIRECT_INDIRECT_OWNERSHIP")
NEEDED_SUB_FIELDS = ("FILING_DATE", "ISSUERCIK", "ISSUERTRADINGSYMBOL")


class Accumulator:
    """Everything the JSON needs, split alive vs delisted. Grows only with P-buys."""

    def __init__(self) -> None:
        self.code_dist: Counter = Counter()
        self.code_dist_by_group: dict = {"alive": Counter(), "delisted": Counter()}
        self.tx_by_year: Counter = Counter()
        self.tx_by_year_group: dict = {"alive": Counter(), "delisted": Counter()}
        self.null_tx: Counter = Counter()
        self.null_sub: Counter = Counter()
        self.n_tx_inuniverse = 0
        self.n_sub_form4 = 0
        self.n_sub_amendment = 0
        self.n_sub_total = 0
        self.n_sub_unmapped = 0
        # {gap_days: count} histograms, not lists -- millions of small ints otherwise
        self.pit_gaps: Counter = Counter()
        self.pit_gaps_group: dict = {"alive": Counter(), "delisted": Counter()}
        self.n_pit_negative = 0
        self.n_pit_missing = 0
        self.bad_trans_year: Counter = Counter()  # implausible TRANS_DATE years (filer typos)
        # P-buys, PIT-gated (issuer was a tier1+2 member on the transaction date)
        self.pbuy_name_month: set = set()
        self.pbuy_events: dict = defaultdict(list)   # code -> [(date, owner_cik)]
        self.pbuy_by_group: Counter = Counter()
        self.pbuy_names_by_group: dict = {"alive": set(), "delisted": set()}
        # P-buys on the UNION basis (member at ANY time) -- supplementary series
        self.pbuy_name_month_union: set = set()
        self.mapped_codes: set = set()
        self.mapped_codes_by_group: dict = {"alive": set(), "delisted": set()}
        # Codes matched to ANY original Form-4 submission. This is the TRUE join/mapping measure:
        # it answers "did the ticker match", independent of whether insiders happened to buy.
        self.filing_matched_codes: set = set()


def aggregate_quarter(zf: zipfile.ZipFile, acc: Accumulator, sym_to_codes: dict,
                      is_delisted: dict, membership) -> dict:
    """Fold one quarterly ZIP into `acc`. Returns a small per-quarter stat block."""
    subs: dict = {}
    q_sub_total = q_sub_form4 = q_sub_amend = 0
    for row in _read_tsv(zf, SUBMISSION_TSV):
        q_sub_total += 1
        doctype = (row.get("DOCUMENT_TYPE") or "").strip()
        if doctype == DOCTYPE_AMENDMENT:
            q_sub_amend += 1
            continue
        if doctype != DOCTYPE_PRIMARY:
            continue
        q_sub_form4 += 1
        for fld in NEEDED_SUB_FIELDS:
            if not (row.get(fld) or "").strip():
                acc.null_sub[fld] += 1
        codes: set = set()
        for sym in normalize_symbols(row.get("ISSUERTRADINGSYMBOL")):
            codes |= sym_to_codes.get(sym, set())
        if not codes:
            acc.n_sub_unmapped += 1
            continue
        acc.filing_matched_codes |= codes
        subs[row["ACCESSION_NUMBER"]] = (parse_edgar_date(row.get("FILING_DATE")), codes)

    acc.n_sub_total += q_sub_total
    acc.n_sub_form4 += q_sub_form4
    acc.n_sub_amendment += q_sub_amend

    owners: dict = defaultdict(set)
    for row in _read_tsv(zf, REPORTINGOWNER_TSV):
        an = row.get("ACCESSION_NUMBER")
        if an in subs:
            oc = (row.get("RPTOWNERCIK") or "").strip()
            if oc:
                owners[an].add(oc)

    q_tx = q_pbuy = 0
    for row in _read_tsv(zf, NONDERIV_TRANS_TSV):
        hit = subs.get(row.get("ACCESSION_NUMBER"))
        if hit is None:
            continue
        filing_date, codes = hit
        q_tx += 1
        acc.n_tx_inuniverse += 1
        code_val = (row.get("TRANS_CODE") or "").strip().upper()
        acc.code_dist[code_val or "MISSING"] += 1
        for fld in NEEDED_TX_FIELDS:
            if not (row.get(fld) or "").strip():
                acc.null_tx[fld] += 1
        td = parse_edgar_date(row.get("TRANS_DATE"))
        if td:
            acc.tx_by_year[td.year] += 1
            if not (PLAUSIBLE_TRANS_YEARS[0] <= td.year <= PLAUSIBLE_TRANS_YEARS[1]):
                acc.bad_trans_year[td.year] += 1
        gap = pit_gap_days(filing_date, td)
        if gap is None:
            acc.n_pit_missing += 1
        else:
            acc.pit_gaps[gap] += 1
            if gap < 0:
                acc.n_pit_negative += 1

        # group split: a code is 'delisted' if flagged delisted in any tier1/2 snapshot entry
        groups = {"delisted" if is_delisted.get(c) else "alive" for c in codes}
        for g in groups:
            acc.code_dist_by_group[g][code_val or "MISSING"] += 1
            if td:
                acc.tx_by_year_group[g][td.year] += 1
            if gap is not None:
                acc.pit_gaps_group[g][gap] += 1

        if code_val != BUY_CODE or td is None:
            continue
        q_pbuy += 1
        ym = month_key(td)
        owner_ids = owners.get(row["ACCESSION_NUMBER"]) or {"UNKNOWN_OWNER"}
        for c in codes:
            acc.pbuy_name_month_union.add((c, ym))
            if not membership.is_member(c, td.isoformat()):
                continue  # PIT gate: issuer was not a tier1+2 member on the trade date
            g = "delisted" if is_delisted.get(c) else "alive"
            acc.pbuy_name_month.add((c, ym))
            acc.pbuy_by_group[g] += 1
            acc.pbuy_names_by_group[g].add(c)
            for oc in owner_ids:
                acc.pbuy_events[c].append((td, oc))

    return {"submissions_total": q_sub_total, "form4_primary": q_sub_form4,
            "form4_amendments_excluded": q_sub_amend,
            "transactions_in_universe": q_tx, "p_buys_in_universe": q_pbuy}


# == universe ===============================================================================
def resolve_universe():
    """tier1+2 union INCLUDING delisted episodes, plus a delisted-ever flag per code."""
    membership = load_tiers(SNAPSHOT_DIR, set(TIERS), survivors_only=False)
    names = membership.all_names()
    delisted_ever: set = set()
    import glob as _glob
    for f in _glob.glob(os.path.join(SNAPSHOT_DIR, "*.json")):
        with open(f) as fh:
            snap = json.load(fh)
        for m in snap.get("members", []):
            if m.get("tier") in TIERS and m.get("delisted"):
                delisted_ever.add(m["code"])
    return membership, sorted(names), {n: (n in delisted_ever) for n in names}


def build_symbol_index(names) -> tuple[dict, int]:
    """EDGAR ticker -> {universe codes}. Many-to-one is possible (reused tickers)."""
    idx: dict = defaultdict(set)
    n_old = 0
    for code in names:
        base = universe_base_code(code)
        if base != code.upper():
            n_old += 1
        idx[base].add(code)
    return dict(idx), n_old


def fetch_sec_ticker_map(sess) -> dict:
    """SEC's free company_tickers.json -- CIK<->ticker for CURRENTLY REGISTERED (alive) names.
    Used ONLY as an independent cross-check on the alive side; it cannot cover delisted names."""
    try:
        r = sess.get(SEC_TICKERS_URL, timeout=HTTP_TIMEOUT)
    except requests.RequestException as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"}
    if r.status_code != 200:
        return {"ok": False, "error": f"HTTP {r.status_code}"}
    try:
        payload = r.json()
    except ValueError:
        return {"ok": False, "error": "response was not JSON"}
    tickers = {}
    for rec in payload.values():
        t = str(rec.get("ticker") or "").strip().upper()
        if t:
            tickers[t] = str(rec.get("cik_str") or "")
    return {"ok": True, "tickers": tickers}


def _git_commit():
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                             timeout=10)
        return (out.stdout.strip() or None) if out.returncode == 0 else None
    except Exception:
        return None


def _write(out: dict, path: str) -> None:
    """Atomic checkpoint write: temp file then replace, so a death mid-write cannot leave a
    truncated JSON. Called after EVERY quarter -- the abandoned EODHD run died leaving nothing."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(out, fh, indent=1, default=str)
    os.replace(tmp, path)


# ==========================================================================================
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--start-quarter", default=START_QUARTER, help="first quarter (e.g. 2015q1)")
    ap.add_argument("--cache-dir", default=CACHE_DIR)
    ap.add_argument("--out", default=OUT_PATH)
    args = ap.parse_args()

    out_path = args.out
    os.makedirs(args.cache_dir, exist_ok=True)
    sess = _session()

    membership, names, is_delisted = resolve_universe()
    n_alive = sum(1 for n in names if not is_delisted[n])
    n_delisted = len(names) - n_alive
    sym_to_codes, n_old_marked = build_symbol_index(names)

    out: dict = {
        "exploratory": True,
        "registered": False,
        "study": ("SEC Form-4 insider-buying COVERAGE PREFLIGHT over the PIT tier1+2 universe "
                  "(incl. delisted episodes) -- coverage, breadth, density only. No signal, no "
                  "returns, no backtest, no verdict beyond the two pre-declared floors."),
        "ledger_note": ("OFF-LEDGER: results/test_ledger.json is untouched (still N=12) and no "
                        "params.py exists for this probe. Not a registered family test."),
        "run_at": datetime.now(timezone.utc).isoformat(),
        "source": {
            "name": "SEC EDGAR Insider Transactions Data Sets (Forms 3/4/5), quarterly ZIPs",
            "discovery_page": DERA_PAGE,
            "why_not_eodhd": (
                "EODHD's /sec-filings/{symbol}/form4 feed 404s for every DELISTED name -- "
                "survivorship-biased at the source, disqualifying for our survivorship-free PIT "
                "methodology; and full pagination needed ~12k calls of a shared daily quota. "
                "EDGAR bulk data has delisted issuers, no quota and no cost."),
            "user_agent": USER_AGENT,
        },
        "definitions": {
            "p_code": ("open-market PURCHASE in Form-4 NON-DERIVATIVE transactions (TRANS_CODE "
                       "'P'); the only code carrying the hypothesized information signal"),
            "cluster_event": (f">= 2 DISTINCT reporting owners (by owner CIK) each with >= 1 "
                              f"P-code buy in the SAME issuer within {CLUSTER_WINDOW_DAYS} days; "
                              "counted NON-OVERLAPPING per issuer"),
            "pit_gap": ("FILING_DATE - TRANS_DATE in days -- the delay before the trade becomes "
                        "public. We would trade on FILING_DATE."),
            "doctype_scope": (f"headline counts use DOCUMENT_TYPE == '{DOCTYPE_PRIMARY}' only; "
                              f"'{DOCTYPE_AMENDMENT}' amendments restate an earlier filing and "
                              "are EXCLUDED to avoid double-counting (their volume is reported)"),
        },
        "declared_floors": {
            "declared_before_run": True,
            "breadth_floor": {"value": BREADTH_FLOOR,
                              "rule": (f"median >= {BREADTH_FLOOR} distinct tier1+2 names per "
                                       "month with >= 1 P-code buy, 2015-2026")},
            "cluster_floor": {"value": CLUSTER_FLOOR,
                              "rule": (f">= {CLUSTER_FLOOR} non-overlapping cluster events over "
                                       "2015-2026")},
        },
        "universe": {
            "tiers": list(TIERS), "snapshot_dir": SNAPSHOT_DIR,
            "n_codes_total": len(names), "n_alive": n_alive, "n_delisted_ever": n_delisted,
            "n_codes_with_old_marker": n_old_marked,
            "basis_note": ("union of tier1+2 membership across all snapshots; 'delisted' = "
                           "flagged delisted in any tier1/2 snapshot member entry"),
        },
    }
    _write(out, out_path)

    # -- discovery -------------------------------------------------------------------------
    zips, disc_status = discover_quarter_zips(sess)
    out["source"]["discovery"] = disc_status
    if not zips:
        out["stopped"] = ("Could not discover quarterly ZIPs on the SEC DERA page. Reporting what "
                          "was found rather than scraping an alternative source.")
        _write(out, out_path)
        print("STOPPED: " + out["stopped"], file=sys.stderr)
        print(json.dumps(disc_status, indent=1), file=sys.stderr)
        return 3

    start_key = quarter_sort_key(args.start_quarter)
    wanted = sorted((q for q in zips if quarter_sort_key(q) >= start_key), key=quarter_sort_key)
    out["source"]["quarters_requested"] = wanted
    out["source"]["latest_quarter_available"] = wanted[-1] if wanted else None
    _write(out, out_path)

    # -- SEC ticker cross-check (alive only, by construction) --------------------------------
    sec_map = fetch_sec_ticker_map(sess)
    time.sleep(SLEEP_SECONDS)

    # -- per-quarter download + parse + aggregate, checkpointing after EACH quarter ----------
    acc = Accumulator()
    quarter_status: dict = {}
    n_ok = 0
    for q in wanted:
        dest = os.path.join(args.cache_dir, f"{q}_form345.zip")
        rec = download_zip(sess, zips[q], dest)
        if rec["status"] == "downloaded":
            time.sleep(SLEEP_SECONDS)
        if rec["status"] == "download_failed":
            quarter_status[q] = rec
            out["quarters"] = quarter_status
            _write(out, out_path)
            print(f"  {q}: DOWNLOAD FAILED -- {rec.get('error')}", file=sys.stderr)
            continue
        try:
            with zipfile.ZipFile(dest) as zf:
                members = set(zf.namelist())
                missing = [t for t in (SUBMISSION_TSV, REPORTINGOWNER_TSV, NONDERIV_TRANS_TSV)
                           if t not in members]
                if missing:
                    rec.update({"status": "parse_failed",
                                "error": f"ZIP missing expected tables: {missing}"})
                else:
                    rec.update(aggregate_quarter(zf, acc, sym_to_codes, is_delisted, membership))
                    rec["status"] = "parsed"
                    n_ok += 1
        except (zipfile.BadZipFile, OSError) as e:
            rec.update({"status": "parse_failed", "error": f"{type(e).__name__}: {str(e)[:200]}"})
        quarter_status[q] = rec
        out["quarters"] = quarter_status
        _write(out, out_path)  # checkpoint: a death here still leaves a readable, honest JSON
        print(f"  {q}: {rec['status']} tx={rec.get('transactions_in_universe', 0)} "
              f"P={rec.get('p_buys_in_universe', 0)}")

    # -- mapping coverage (the real bottleneck; reported prominently) ------------------------
    for (code, _ym) in acc.pbuy_name_month_union:
        acc.mapped_codes.add(code)
        acc.mapped_codes_by_group["delisted" if is_delisted.get(code) else "alive"].add(code)
    seen_any: set = set()
    for g in ("alive", "delisted"):
        seen_any |= acc.mapped_codes_by_group[g]
    n_map_alive = len(acc.mapped_codes_by_group["alive"])
    n_map_del = len(acc.mapped_codes_by_group["delisted"])
    n_join_alive = sum(1 for c in acc.filing_matched_codes if not is_delisted.get(c))
    n_join_del = sum(1 for c in acc.filing_matched_codes if is_delisted.get(c))
    sec_alive_hits = 0
    if sec_map.get("ok"):
        sec_alive_hits = sum(1 for n in names
                             if not is_delisted[n] and universe_base_code(n) in sec_map["tickers"])

    out["cik_ticker_mapping"] = {
        "method": ("JOIN ON SUBMISSION.ISSUERTRADINGSYMBOL (the ticker is carried IN the EDGAR "
                   "data itself), matched to universe codes with the EODHD '_oldN' superseded "
                   "marker stripped. Issuer CIK is read but not required for the join."),
        "cached_eodhd_cik_path": {
            "usable": False,
            "reason": ("PLANNED PATH UNAVAILABLE, reported not worked around: no cached EODHD "
                       "payload retains a CIK. data/{cashprof,pit_qualfactor,live_gp}_"
                       "fundamentals.json store DISTILLED PIT rows only (period_end_date, "
                       "filing_date, revenue/assets/shares...), and data/eodhd_raw_history/ is "
                       "price+split history. The raw 'General' block (which is where EODHD "
                       "exposes CIK) was never persisted. Spending EODHD API calls to recover it "
                       "was out of scope, so the EDGAR-native ticker join is used instead -- "
                       "which is strictly better here, since it covers delisted issuers too."),
        },
        "sec_company_tickers_crosscheck": {
            "url": SEC_TICKERS_URL,
            "ok": sec_map.get("ok", False),
            "error": sec_map.get("error"),
            "n_tickers": len(sec_map.get("tickers", {})) if sec_map.get("ok") else None,
            "alive_universe_codes_present": sec_alive_hits if sec_map.get("ok") else None,
            "note": ("cross-check only -- this file lists CURRENTLY registered issuers, so by "
                     "construction it cannot cover delisted names and is NOT used for the join"),
        },
        "coverage_join": {
            "definition": ("THE MAPPING NUMBER: universe codes matched to >= 1 original Form-4 "
                           "SUBMISSION of any kind. Isolates whether the ticker join worked, "
                           "independent of whether insiders happened to buy."),
            "alive": {"n_universe": n_alive, "n_matched": n_join_alive,
                      "frac": round(n_join_alive / n_alive, 4) if n_alive else None},
            "delisted": {"n_universe": n_delisted, "n_matched": n_join_del,
                         "frac": round(n_join_del / n_delisted, 4) if n_delisted else None},
            "total": {"n_universe": len(names), "n_matched": len(acc.filing_matched_codes),
                      "frac": (round(len(acc.filing_matched_codes) / len(names), 4)
                               if names else None)},
        },
        "coverage_pbuy": {
            "definition": ("A SEPARATE, STRICTLY SMALLER number: codes matched to >= 1 P-code "
                           "BUY. The shortfall vs coverage_join is BUY INCIDENCE (the name filed "
                           "Form 4s but no insider bought on the open market), NOT a mapping "
                           "failure. Reported apart so the two are never conflated."),
            "alive": {"n_universe": n_alive, "n_with_pbuy": n_map_alive,
                      "frac": round(n_map_alive / n_alive, 4) if n_alive else None},
            "delisted": {"n_universe": n_delisted, "n_with_pbuy": n_map_del,
                         "frac": round(n_map_del / n_delisted, 4) if n_delisted else None},
            "total": {"n_universe": len(names), "n_with_pbuy": len(seen_any),
                      "frac": round(len(seen_any) / len(names), 4) if names else None},
        },
        "unmatched_universe_codes": {
            "n_alive": n_alive - n_join_alive, "n_delisted": n_delisted - n_join_del,
            "meaning": ("codes with NO matched Form-4 submission at all. Causes are not separable "
                        "from this data set: a genuinely non-filing issuer (ETF/trust/ADR that "
                        "ranked into the tiers by dollar volume, warrant/unit tickers like "
                        "HIMS-WS), a ticker EDGAR records differently, or a real join miss. Not "
                        "guessed at -- counted and left visible."),
        },
        "unmapped_form4_submissions": acc.n_sub_unmapped,
        "unmapped_note": ("Form-4 submissions whose issuer ticker matched no tier1+2 code -- "
                          "expected and correct: EDGAR covers every US registrant, our universe "
                          "is the top ~1500 by dollar volume."),
        "reused_ticker_caveat": (f"{n_old_marked} universe codes carry the EODHD '_oldN' "
                                 "superseded-ticker marker. Their episodes are disambiguated by "
                                 "the PIT membership gate on the transaction date, NOT by issuer "
                                 "CIK (our snapshots carry none) -- a disclosed approximation."),
    }

    # -- breadth (PIT-gated primary; union supplementary) ------------------------------------
    parsed_quarters = [q for q, r in quarter_status.items() if r.get("status") == "parsed"]
    last_q = max(parsed_quarters, key=quarter_sort_key) if parsed_quarters else None
    first_q = min(parsed_quarters, key=quarter_sort_key) if parsed_quarters else None
    if last_q:
        ly, lq = quarter_sort_key(last_q)
        end_month = f"{ly:04d}-{lq * 3:02d}"
    else:
        end_month = STUDY_START_MONTH
    # Window start = the first month we actually PARSED, never the earliest transaction date
    # seen: filings routinely report trades from years earlier, and letting one stale-dated row
    # stretch the window backwards would pad the series with phantom zeros and crush the median.
    if first_q:
        fy, fq = quarter_sort_key(first_q)
        data_start_month = f"{fy:04d}-{(fq - 1) * 3 + 1:02d}"
    else:
        data_start_month = STUDY_START_MONTH
    union_start = max(STUDY_START_MONTH, data_start_month)
    months_union = month_range(union_start, end_month)
    # ...and additionally clipped to where the PIT universe actually has members.
    pit_start = first_populated_month(membership, months_union) or union_start
    months_pit = month_range(pit_start, end_month)
    series_pit = monthly_breadth_series(acc.pbuy_name_month, months_pit)
    series_union = monthly_breadth_series(acc.pbuy_name_month_union, months_union)
    bq = quantiles(series_pit, qs=(0.25, 0.5, 0.75))
    breadth_median = bq.get("p50")
    breadth_pass = breadth_median is not None and breadth_median >= BREADTH_FLOOR

    cluster_total = sum(cluster_events(ev) for ev in acc.pbuy_events.values())
    cluster_by_group = {"alive": 0, "delisted": 0}
    for code, ev in acc.pbuy_events.items():
        cluster_by_group["delisted" if is_delisted.get(code) else "alive"] += cluster_events(ev)
    cluster_pass = cluster_total >= CLUSTER_FLOOR

    gap_all = quantiles_from_histogram(acc.pit_gaps, qs=(0.5, 0.9, 0.99))
    out["breadth"] = {
        "definition": ("distinct tier1+2 names per month with >= 1 P-code buy, counting a name "
                       "only in months when it was a PIT member (membership.is_member on the "
                       "transaction date)"),
        "basis": "PIT-gated (primary)",
        "window": {"first_month": months_pit[0] if months_pit else None,
                   "last_month": months_pit[-1] if months_pit else None,
                   "n_months": len(months_pit)},
        "window_note": ("starts when the first PIT snapshot takes effect -- before that the "
                        "universe has no members, so an earlier zero would measure our snapshot "
                        "start, not the data"),
        "median": breadth_median, "p25": bq.get("p25"), "p75": bq.get("p75"),
        "min": min(series_pit) if series_pit else None,
        "max": max(series_pit) if series_pit else None,
        "monthly_counts": series_pit,
        "months": months_pit,
        "floor": BREADTH_FLOOR, "passes_floor": breadth_pass,
        "union_basis_supplementary": {
            "definition": ("same count WITHOUT the PIT gate -- a name counts if it was EVER a "
                           "tier1+2 member; an upper bound on the PIT-gated series"),
            "median": quantiles(series_union, qs=(0.5,)).get("p50"),
            "n_months": len(months_union),
        },
        "tail_bias_note": ("the final month(s) are undercounted: a Form 4 for a late-quarter "
                           "trade is often filed in the NEXT quarter, which is not yet published. "
                           "The bias is DOWNWARD, so it can only make this verdict more "
                           "conservative."),
    }
    out["cluster"] = {
        "definition": out["definitions"]["cluster_event"],
        "basis": "PIT-gated P-buys, owner identity = RPTOWNERCIK",
        "total_events": cluster_total,
        "by_group": cluster_by_group,
        "n_issuers_with_any_pbuy": len(acc.pbuy_events),
        "floor": CLUSTER_FLOOR, "passes_floor": cluster_pass,
    }
    out["pit_gap_days"] = {
        "definition": "FILING_DATE - TRANS_DATE (days), over all in-universe Form-4 transactions",
        "median": gap_all.get("p50"), "p90": gap_all.get("p90"), "p99": gap_all.get("p99"),
        "n": gap_all.get("n"),
        "min": min(acc.pit_gaps) if acc.pit_gaps else None,
        "max": max(acc.pit_gaps) if acc.pit_gaps else None,
        "tail_note": ("min/max are dominated by filer typos (see data_bugs.implausible_"
                      "transaction_years) -- read the median/p90/p99, which are typo-robust"),
        "by_group": {
            g: {"median": quantiles_from_histogram(acc.pit_gaps_group[g], qs=(0.5,)).get("p50"),
                "p90": quantiles_from_histogram(acc.pit_gaps_group[g], qs=(0.9,)).get("p90"),
                "n": sum(acc.pit_gaps_group[g].values())}
            for g in ("alive", "delisted")
        },
        "negative_gaps_filed_before_trade": acc.n_pit_negative,
        "negative_gap_note": ("filed BEFORE the reported trade date -- a DATA BUG in the filing. "
                              "Counted and flagged, never silently repaired or dropped."),
        "missing_gap_rows": acc.n_pit_missing,
    }

    tx_total = acc.n_tx_inuniverse
    p_count = acc.code_dist.get(BUY_CODE, 0)
    out["density"] = {
        "basis": ("in-universe original Form-4 (DOCUMENT_TYPE '4') NON-DERIVATIVE transactions "
                  "over the parsed quarters"),
        "form4_submissions_matched": acc.n_sub_form4,
        "form4_amendments_excluded": acc.n_sub_amendment,
        "transactions_in_universe": tx_total,
        "transaction_code_distribution": dict(acc.code_dist.most_common()),
        "p_code_share_of_transactions": round(p_count / tx_total, 4) if tx_total else None,
        "p_code_count": p_count,
        "transaction_code_distribution_by_group": {
            g: dict(acc.code_dist_by_group[g].most_common()) for g in ("alive", "delisted")
        },
        "transactions_by_year": {str(k): v for k, v in sorted(acc.tx_by_year.items())},
        "transactions_by_year_by_group": {
            g: {str(k): v for k, v in sorted(acc.tx_by_year_group[g].items())}
            for g in ("alive", "delisted")
        },
        "null_rates_needed_transaction_fields": {
            f: (round(acc.null_tx[f] / tx_total, 4) if tx_total else None)
            for f in NEEDED_TX_FIELDS
        },
        "null_counts_needed_submission_fields": {f: acc.null_sub[f] for f in NEEDED_SUB_FIELDS},
        "code_legend": ("P=open-market purchase; S=open-market sale; A=grant/award; M=option "
                        "exercise; F=tax withholding; G=gift; D=disposition to issuer; "
                        "C=conversion; J/K/L/U/W/X/Z/I/E/O=other per README appendix 6.2"),
    }
    n_bad_year = sum(acc.bad_trans_year.values())
    out["data_bugs"] = {
        "policy": ("every anomaly below is COUNTED and REPORTED, never repaired, interpolated or "
                   "silently dropped -- repairing a date would invent data the filing lacks"),
        "implausible_transaction_years": {
            "plausible_range": list(PLAUSIBLE_TRANS_YEARS),
            "n_transactions": n_bad_year,
            "frac_of_in_universe": round(n_bad_year / tx_total, 6) if tx_total else None,
            "years_seen": {str(y): c for y, c in sorted(acc.bad_trans_year.items())},
            "cause": ("TWO KINDS, not distinguishable from this data set alone: (1) unambiguous "
                      "typos -- two-digit years that parse to year 15/16/23/24/25 AD, and "
                      "future-dated years after the last published quarter; (2) years in the "
                      "recent past (roughly 1990-2013), which are EITHER typos OR genuine "
                      "delinquent late filings by a filer reporting an old trade. We do not "
                      "guess which, and we do not correct either."),
            "effect_on_headline": ("EXCLUDED from the breadth series by the window clip (they "
                                   "fall outside 2015-07..latest) and from cluster counts for the "
                                   "same reason; they DO sit in the code distribution and inflate "
                                   "the PIT-gap min/max tail, which is why the gap is reported by "
                                   "median/p90/p99"),
        },
        "negative_pit_gaps": {
            "n_transactions": acc.n_pit_negative,
            "frac_of_in_universe": (round(acc.n_pit_negative / tx_total, 6) if tx_total else None),
            "meaning": "FILING_DATE earlier than TRANS_DATE -- impossible; a filer error",
        },
        "missing_transaction_price": {
            "field": "TRANS_PRICEPERSHARE",
            "null_rate": (round(acc.null_tx["TRANS_PRICEPERSHARE"] / tx_total, 4)
                          if tx_total else None),
            "meaning": ("expected, not a defect: grants/awards (code A) and tax withholding (F) "
                        "often carry no price. Does not affect P-code buy counting."),
        },
    }
    out["pbuy_alive_vs_delisted"] = {
        "p_buys": dict(acc.pbuy_by_group),
        "distinct_names_with_a_pbuy": {g: len(acc.pbuy_names_by_group[g])
                                       for g in ("alive", "delisted")},
        "note": ("the point of the EDGAR pivot: delisted issuers ARE present here, so this split "
                 "is measurable at all -- it was structurally unavailable on EODHD's feed"),
    }
    out["freshness"] = {
        "informational_only": True,
        "quarterly_publication_lag": ("the data sets are published AFTER the quarter ends, so "
                                      "this source is for BACKTESTS"),
        "live_leg_note": ("a live leg would read EDGAR's real-time daily index / full-text search "
                          "feeds instead (also free); not probed here"),
        "latest_quarter_parsed": last_q,
    }
    out["schema_notes"] = {
        "verified_from": "the data set's own README inside each ZIP (section: table field lists)",
        "readme_member_name_varies": ("'insider_transactions_readme.htm' in older vintages, "
                                      "'FORM_345_readme.htm' in the newest -- handled by name"),
        "date_format": "DD-MON-YYYY (e.g. '31-MAR-2015'), NOT ISO",
        "acceptance_datetime": ("ABSENT. Neither the 2015q1 nor the 2026q2 SUBMISSION table has an "
                                "acceptance-datetime column; FILING_DATE is the only "
                                "public-availability anchor the data set provides. Intraday "
                                "timing would need EDGAR's filing index, not these ZIPs."),
        "schema_drift": ("2026q2 SUBMISSION adds AFF10B5ONE (Rule 10b5-1 plan flag), absent in "
                         "2015q1. Columns are read BY NAME, so the drift is harmless."),
        "tsv_quoting": ("read with QUOTE_NONE: the files are unquoted TSV and free-text columns "
                        "contain bare double quotes that the default dialect would merge rows on"),
        "issuer_symbol_is_free_text": ("ISSUERTRADINGSYMBOL holds values like 'GEF, GEF-B' (two "
                                       "symbols), 'NTIP-NYSE' and 'PCG-PREF' (decorated). We "
                                       "split on separators and keep decorated forms as-is rather "
                                       "than inventing a base ticker."),
    }
    out["quarters_summary"] = {
        "n_requested": len(wanted), "n_parsed": n_ok,
        "n_failed": len(wanted) - n_ok,
        "failed": {q: r.get("error") for q, r in quarter_status.items()
                   if r.get("status") not in ("parsed",)},
    }
    out["reproduce"] = REPRODUCE
    out["git_commit"] = _git_commit()
    out["conclusion"] = (
        "SEC FORM-4 INSIDER-BUYING COVERAGE PREFLIGHT (exploratory, off-ledger; descriptive only "
        "-- no signal, no returns, no verdict beyond the two pre-declared floors). "
        f"SOURCE: EDGAR bulk quarterly data sets, {n_ok}/{len(wanted)} quarters parsed "
        f"({wanted[0] if wanted else '?'}..{last_q}). "
        f"MAPPING (the real bottleneck): the ticker join matched {n_join_alive}/{n_alive} alive and "
        f"{n_join_del}/{n_delisted} delisted tier1+2 codes to >= 1 Form-4 submission; of those, "
        f"{n_map_alive} alive and {n_map_del} delisted had >= 1 actual P-code BUY (the gap is buy "
        "incidence, not a join failure). The planned cached-EODHD CIK path was UNAVAILABLE (no "
        "cached payload retains CIK) -- the join runs on EDGAR's own ISSUERTRADINGSYMBOL instead, "
        "which also covers delisted issuers. "
        f"DENSITY: P-code buys are {out['density']['p_code_share_of_transactions']} of "
        f"{tx_total} in-universe non-derivative transactions ({p_count} buys). "
        f"BREADTH floor ({BREADTH_FLOOR}/month): observed median {breadth_median} -> "
        f"{'PASS' if breadth_pass else 'FAIL'}. "
        f"CLUSTER floor ({CLUSTER_FLOOR}): observed {cluster_total} non-overlapping events -> "
        f"{'PASS' if cluster_pass else 'FAIL'}. "
        f"PIT gap: median {gap_all.get('p50')}d, p90 {gap_all.get('p90')}d, p99 "
        f"{gap_all.get('p99')}d. DATA BUGS (counted, not repaired): {acc.n_pit_negative} "
        f"negative gaps and {n_bad_year} transactions with an implausible year. "
        "Coverage only -- nothing here says the signal works; that needs a registered test.")

    _write(out, out_path)
    print(f"\nWrote {out_path}")
    print(f"  quarters parsed   : {n_ok}/{len(wanted)}")
    print(f"  join alive        : {n_join_alive}/{n_alive}   (>=1 Form-4 submission)")
    print(f"  join delisted     : {n_join_del}/{n_delisted}   (>=1 Form-4 submission)")
    print(f"  P-buy alive       : {n_map_alive}/{n_alive}")
    print(f"  P-buy delisted    : {n_map_del}/{n_delisted}")
    print(f"  P share of tx     : {out['density']['p_code_share_of_transactions']} "
          f"({p_count}/{tx_total})")
    print(f"  breadth median    : {breadth_median} (floor {BREADTH_FLOOR}) -> "
          f"{'PASS' if breadth_pass else 'FAIL'}")
    print(f"  cluster events    : {cluster_total} (floor {CLUSTER_FLOOR}) -> "
          f"{'PASS' if cluster_pass else 'FAIL'}")
    print(f"  PIT gap median/p90: {gap_all.get('p50')}d / {gap_all.get('p90')}d")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
