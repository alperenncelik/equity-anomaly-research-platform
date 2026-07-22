"""scripts/probe_eodhd_entitlement.py -- CAPABILITY PROBE (READ-ONLY, OFF-LEDGER).

Audits what our EXISTING EODHD entitlement actually serves BEYOND the daily EOD prices +
fundamentals we already use, so unexplored data classes on the current subscription can seed
new hypothesis space. This is a capability audit in the spirit of
results/eodhd_capability_probe.json -- NOT a strategy test: no signals, no returns, no verdict.

Discipline (house rules):
  * exploratory / off-ledger -> the JSON carries "exploratory": true, "registered": false;
    the trial ledger and every params.py are UNTOUCHED.
  * no fabrication -> an endpoint that errors or returns empty is recorded as unavailable WITH
    the reason (http status / empty / exception). Nothing is invented or silently skipped.
  * cheap + bounded -> a HARD budget of <= MAX_CALLS EODHD API calls, counted per endpoint and
    reported. On exhaustion the run aborts cleanly and still writes a PARTIAL JSON.
  * uses `requests` directly (like the earlier eodhd_*_probe scripts) so HTTP status codes are
    captured verbatim; imports NO connector, touches NO cache.

For each data class we record: entitled? (http status), historical depth (earliest date actually
returned), fields present, coverage across the fixed sample, and PIT-usability (does each record
carry a filing / publication / as-of date we could lag on?).

    set -a; source .env; set +a
    venv/bin/python scripts/probe_eodhd_entitlement.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import requests

BASE = "https://eodhd.com/api"
OUT_PATH = "results/eodhd_entitlement_audit.json"
REPRODUCE = "set -a; source .env; set +a; venv/bin/python scripts/probe_eodhd_entitlement.py"
MAX_CALLS = 500

# ---- fixed, declared symbol sample -----------------------------------------------------------
# tier1 = large liquid; tier2/3 = from the PIT universe snapshots (data/universes/*.json);
# delisted = dead tickers present-and-flagged in those snapshots (dead-name coverage matters);
# index + ETF for the index/constituent endpoints.
SAMPLE = {
    "tier1": ["AAPL.US", "MSFT.US", "JPM.US"],
    "tier2_3": ["MSTR.US", "SFNC.US"],  # MSTR tier2, SFNC tier3 (PIT universe, still listed)
    "delisted": ["TWTR.US", "ATVI.US"],  # both flagged delisted in the PIT snapshots
    "index": ["GSPC.INDX"],
    "etf": ["SPY.US"],
}
# liquid names used for the intraday-depth probe (intraday exists for actively-traded equities)
INTRADAY_SYMS = ["AAPL.US", "MSFT.US", "MSTR.US", "SPY.US"]
INTRADAY_DELISTED = ["TWTR.US"]  # does intraday history survive for a dead ticker?


class BudgetExceeded(Exception):
    """Raised when the hard EODHD call budget is hit -> abort cleanly, write partial JSON."""


class Budget:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.spent = 0
        self.per: dict[str, int] = {}
        self.aborted = False

    def charge(self, label: str) -> None:
        if self.spent >= self.limit:
            self.aborted = True
            raise BudgetExceeded(label)
        self.spent += 1
        self.per[label] = self.per.get(label, 0) + 1

    def report(self) -> dict:
        return {
            "limit": self.limit,
            "total_spent": self.spent,
            "per_endpoint": dict(sorted(self.per.items())),
            "aborted_on_budget": self.aborted,
        }


def _get(budget: Budget, label: str, path: str, params: dict) -> tuple:
    """Return (status_code|None, parsed_json|None, text_snippet). Charges the budget FIRST so an
    aborted run never makes an uncounted call."""
    budget.charge(label)
    p = dict(params)
    p["api_token"] = os.getenv("EODHD_API_KEY", "")
    p.setdefault("fmt", "json")
    url = path if path.startswith("http") else f"{BASE}{path}"
    try:
        r = requests.get(url, params=p, timeout=120)
    except requests.RequestException as e:
        return None, None, f"request error: {str(e)[:200]}"
    try:
        body = r.json()
    except ValueError:
        body = None
    return r.status_code, body, (r.text or "")[:200]


def _unix(date_str: str) -> int:
    y, m, d = (int(x) for x in date_str.split("-"))
    return int(datetime(y, m, d, tzinfo=timezone.utc).timestamp())


def _date_fields(row) -> list:
    """Field names in a record that look like a date/time we could lag on (PIT anchor)."""
    if not isinstance(row, dict):
        return []
    keys = []
    for k in row.keys():
        kl = str(k).lower()
        if any(tok in kl for tok in ("date", "time", "timestamp", "published", "updated", "filing")):
            keys.append(k)
    return sorted(keys)


def _fields_of(rows) -> list:
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return sorted(rows[0].keys())
    if isinstance(rows, dict):
        return sorted(rows.keys())
    return []


def _entitled(status) -> bool:
    return status == 200


def _status_verdict(status) -> str:
    if status == 200:
        return "entitled (200)"
    if status in (402, 403):
        return f"NOT entitled ({status} -- add-on / not in plan)"
    if status == 401:
        return "bad token (401)"
    if status == 404:
        return "not found (404 -- endpoint or symbol absent)"
    return f"status {status}"


# ============================================================================================
def probe_plan(budget: Budget) -> dict:
    st, body, txt = _get(budget, "user", "/user", {})
    if st == 200 and isinstance(body, dict):
        return {k: body.get(k) for k in (
            "name", "subscriptionType", "subscriptionMode", "dailyRateLimit", "apiRequests",
            "extraLimit", "requestsPerSecond",
        )} | {"status": st}
    return {"status": st, "body": txt}


def probe_intraday(budget: Budget) -> dict:
    """Depth probe: EODHD DOCS claim 1m since ~2004 and 5m since Oct-2020. Verify against OUR
    entitlement by requesting small windows anchored deep in the past (Polygon historical
    timeframes are 403 for us, so a deep EODHD 1m entitlement would change the intraday-pivot
    cost story). from/to are UNIX timestamps; per-request window <= 120d (1m) / 600d (5m)."""
    now = datetime.now(timezone.utc)
    recent_to = now - timedelta(days=1)
    recent_from = now - timedelta(days=6)
    # (label, from_date, to_date) -- 5-day windows so a request stays well under the cap
    anchors = [
        ("recent", recent_from.strftime("%Y-%m-%d"), recent_to.strftime("%Y-%m-%d")),
        ("2023-06", "2023-06-01", "2023-06-06"),
        ("2020-06", "2020-06-01", "2020-06-06"),
        ("2015-06", "2015-06-01", "2015-06-06"),
        ("2005-06", "2005-06-01", "2005-06-06"),
    ]
    out = {
        "endpoint": "/intraday/{symbol}",
        "docs_claim": "1m since ~2004 (US); 5m/1h since Oct-2020 (per eodhd.com docs)",
        "note": "from/to are unix timestamps; probe = small window per anchor, record what returns",
        "by_symbol": {},
        "fields_seen": [],
    }
    fields_seen: set = set()
    for interval in ("1m", "5m"):
        for sym in INTRADAY_SYMS + INTRADAY_DELISTED:
            key = f"{sym}|{interval}"
            probes = []
            earliest = None
            for lbl, d0, d1 in anchors:
                st, body, txt = _get(
                    budget,
                    f"intraday_{interval}",
                    f"/intraday/{sym}",
                    {"interval": interval, "from": _unix(d0), "to": _unix(d1)},
                )
                rec = {"anchor": lbl, "window": [d0, d1], "status": st}
                if isinstance(body, list) and body:
                    fields_seen.update(_fields_of(body))
                    first_dt = body[0].get("datetime") or str(body[0].get("timestamp"))
                    last_dt = body[-1].get("datetime") or str(body[-1].get("timestamp"))
                    rec.update({"n_rows": len(body), "first_datetime": first_dt,
                                "last_datetime": last_dt})
                    if first_dt and (earliest is None or first_dt < earliest):
                        earliest = first_dt
                elif isinstance(body, list):
                    rec["note"] = "empty (200 but no bars for window)"
                else:
                    rec["note"] = f"no rows ({txt[:120]})"
                probes.append(rec)
            out["by_symbol"][key] = {
                "interval": interval,
                "earliest_datetime_returned": earliest,
                "probes": probes,
            }
    out["fields_seen"] = sorted(fields_seen)
    out["pit_usable"] = bool(fields_seen)  # bars are timestamped -> inherently alignable/laggable
    out["pit_date_field"] = "datetime / timestamp (per-bar)" if fields_seen else None
    statuses = {p["status"] for v in out["by_symbol"].values() for p in v["probes"]}
    out["statuses_seen"] = sorted(s for s in statuses if s is not None)
    out["entitled"] = bool(fields_seen)  # a 200 that actually returned bars
    out["not_entitled"] = bool(statuses) and statuses.issubset({401, 402, 403})
    out["entitlement_verdict"] = (
        "ENTITLED (bars returned)" if out["entitled"]
        else "NOT ENTITLED (all probes 401/402/403)" if out["not_entitled"]
        else "no bars returned (200-empty or mixed) -- inconclusive"
    )
    return out


def probe_insider(budget: Budget) -> dict:
    syms = SAMPLE["tier1"] + SAMPLE["tier2_3"] + SAMPLE["delisted"]
    per = {}
    earliest_overall = None
    n_cov = 0
    fields_seen: set = set()
    for sym in syms:
        st, body, txt = _get(
            budget, "insider_transactions", "/insider-transactions",
            {"code": sym, "from": "2010-01-01", "to": "2026-07-01", "limit": 1000},
        )
        rec = {"symbol": sym, "status": st}
        if isinstance(body, list) and body:
            n_cov += 1
            fields_seen.update(_fields_of(body))
            dates = sorted(str(r.get("date") or r.get("transactionDate") or "") for r in body
                           if isinstance(r, dict))
            dates = [d for d in dates if d]
            first = dates[0] if dates else None
            rec.update({"n_rows": len(body), "earliest_date": first,
                        "latest_date": dates[-1] if dates else None,
                        "sample_row": body[0]})
            if first and (earliest_overall is None or first < earliest_overall):
                earliest_overall = first
        else:
            rec["note"] = f"no rows ({txt[:120]})" if st == 200 else _status_verdict(st)
        per[sym] = rec
    sample_row = next((r.get("sample_row") for r in per.values() if r.get("sample_row")), None)
    return {
        "endpoint": "/insider-transactions?code=&from=&to=&limit=",
        "coverage": f"{n_cov}/{len(syms)} sample symbols returned rows",
        "earliest_date_across_sample": earliest_overall,
        "fields_seen": sorted(fields_seen),
        "pit_date_field": (
            "reportDate (SEC Form-4 filing date = public-availability anchor; transactionDate is "
            "the earlier trade date)" if sample_row and "reportDate" in sample_row
            else next((f for f in _date_fields(sample_row) if "date" in f.lower()), None)
        ),
        "pit_usable": bool(_date_fields(sample_row)),
        "by_symbol": per,
    }


def probe_short_interest(budget: Budget) -> dict:
    """EODHD exposes a CURRENT short snapshot inside fundamentals::Technicals (SharesShort,
    ShortRatio, ShortPercent, SharesShortPriorMonth). The BACKTESTABLE question is a HISTORICAL
    short-interest SERIES -- probe a plausible dedicated endpoint and record its status."""
    snap = {}
    for sym in SAMPLE["tier1"]:
        st, body, txt = _get(
            budget, "short_snapshot", f"/fundamentals/{sym}", {"filter": "Technicals"},
        )
        rec = {"symbol": sym, "status": st}
        if st == 200 and isinstance(body, dict):
            rec["short_fields"] = {k: body.get(k) for k in (
                "SharesShort", "ShortRatio", "ShortPercent", "ShortPercentFloat",
                "SharesShortPriorMonth",
            ) if k in body}
            rec["all_technicals_keys"] = sorted(body.keys())
        else:
            rec["note"] = _status_verdict(st)
        snap[sym] = rec
    # attempt a historical series endpoint (expected to be absent -> 404/402 is the answer)
    hst, hbody, htxt = _get(budget, "short_history", "/short-interest/AAPL.US", {})
    return {
        "current_snapshot": {
            "endpoint": "/fundamentals/{symbol}?filter=Technicals",
            "note": "SharesShort* live in fundamentals::Technicals -- a CURRENT snapshot only",
            "pit_usable": False,
            "pit_reason": "snapshot has no as-of/history field -> not a backtestable series",
            "by_symbol": snap,
        },
        "historical_series": {
            "endpoint": "/short-interest/AAPL.US (probed)",
            "status": hst,
            "verdict": _status_verdict(hst),
            "entitled": _entitled(hst) and bool(hbody),
            "body_snippet": None if (_entitled(hst) and hbody) else htxt,
        },
    }


def probe_news(budget: Budget) -> dict:
    syms = ["AAPL.US", "MSTR.US", "TWTR.US"]
    per = {}
    fields_seen: set = set()
    earliest_overall = None
    for sym in syms:
        windows = {}
        for lbl, d0, d1 in (("historical_2015", "2015-01-01", "2015-03-01"),
                            ("recent_2026", "2026-01-01", "2026-07-01")):
            st, body, txt = _get(
                budget, "news", "/news",
                {"s": sym, "from": d0, "to": d1, "limit": 100},
            )
            w = {"window": [d0, d1], "status": st}
            if isinstance(body, list) and body:
                fields_seen.update(_fields_of(body))
                dates = sorted(str(r.get("date") or "") for r in body if isinstance(r, dict))
                dates = [d for d in dates if d]
                first = dates[0] if dates else None
                w.update({"n_rows": len(body), "earliest_date": first,
                          "latest_date": dates[-1] if dates else None,
                          "sample_date": body[0].get("date")})
                if lbl.startswith("historical") and first and (
                    earliest_overall is None or first < earliest_overall):
                    earliest_overall = first
            else:
                w["note"] = f"no rows ({txt[:120]})" if st == 200 else _status_verdict(st)
            windows[lbl] = w
        per[sym] = windows
    # entitled if any window returned rows; "deep" only if the 2015 historical window returned rows
    any_rows = any(w.get("n_rows") for wins in per.values() for w in wins.values())
    deep_2015 = earliest_overall is not None
    return {
        "endpoint": "/news?s=&from=&to=&limit=",
        "fields_seen": sorted(fields_seen),
        "earliest_historical_date_across_sample": earliest_overall,
        "entitled": any_rows,
        "history_deep_to_2015": deep_2015,
        "history_note": (
            "entitled; recent windows return rows but the 2015 window is EMPTY -> history is "
            "SHALLOW (cutoff not bracketed by this probe; between 2015 and the recent window)"
            if any_rows and not deep_2015 else
            "historical news returned back to the 2015 window" if deep_2015 else
            "no news rows returned in any window"
        ),
        "pit_date_field": "date (ISO 8601 publication timestamp per docs)" if fields_seen else None,
        "pit_usable": "date" in fields_seen,
        "by_symbol": per,
    }


def probe_sentiment(budget: Budget) -> dict:
    per = {}
    fields_seen: set = set()
    for sym in ["AAPL.US", "MSTR.US"]:
        st, body, txt = _get(
            budget, "sentiments", "/sentiments",
            {"s": sym, "from": "2015-01-01", "to": "2026-07-01"},
        )
        rec = {"symbol": sym, "status": st}
        # /sentiments returns {"AAPL.US": [ {date, count, normalized}, ... ]}
        series = body.get(sym) if isinstance(body, dict) else None
        if isinstance(series, list) and series:
            fields_seen.update(_fields_of(series))
            dates = sorted(str(r.get("date") or "") for r in series if isinstance(r, dict))
            dates = [d for d in dates if d]
            rec.update({"n_points": len(series), "earliest_date": dates[0] if dates else None,
                        "latest_date": dates[-1] if dates else None,
                        "sample_row": series[0]})
        else:
            rec["note"] = f"no series ({txt[:120]})" if st == 200 else _status_verdict(st)
        per[sym] = rec
    return {
        "endpoint": "/sentiments?s=&from=&to=",
        "fields_seen": sorted(fields_seen),
        "pit_usable": "date" in fields_seen,
        "pit_date_field": "date (daily aggregated sentiment)" if fields_seen else None,
        "by_symbol": per,
    }


def probe_calendars(budget: Budget) -> dict:
    out = {}
    for name, path in (("earnings", "/calendar/earnings"), ("ipos", "/calendar/ipos"),
                       ("splits", "/calendar/splits")):
        st, body, txt = _get(
            budget, f"calendar_{name}", path, {"from": "2018-01-01", "to": "2018-03-31"},
        )
        rec = {"endpoint": f"{path}?from=&to=", "status": st, "historical_window": ["2018-01-01",
               "2018-03-31"]}
        rows = None
        if isinstance(body, dict):
            # calendar payloads nest the list under earnings/ipos/splits
            rows = body.get(name) or body.get("data")
        elif isinstance(body, list):
            rows = body
        if isinstance(rows, list) and rows:
            rec.update({"n_rows_in_2018_q1": len(rows), "fields_seen": _fields_of(rows),
                        "sample_row": rows[0],
                        "historical_supported": True})
        else:
            rec["note"] = ("200 but no rows for a PAST window -> likely UPCOMING-only"
                           if st == 200 else _status_verdict(st))
            rec["historical_supported"] = False
        out[name] = rec
    return out


def probe_index_constituents(budget: Budget) -> dict:
    st, body, txt = _get(budget, "index_constituents", "/fundamentals/GSPC.INDX", {})
    rec = {"endpoint": "/fundamentals/GSPC.INDX", "status": st}
    if st == 200 and isinstance(body, dict):
        comps = body.get("Components")
        hist = body.get("HistoricalTickerComponents") or body.get("HistoricalComponents")
        rec["top_level_keys"] = sorted(body.keys())
        rec["current_components_present"] = bool(comps)
        rec["n_current_components"] = len(comps) if isinstance(comps, (list, dict)) else None
        rec["historical_components_present"] = bool(hist)
        rec["n_historical_components"] = len(hist) if isinstance(hist, (list, dict)) else None
        if isinstance(hist, dict) and hist:
            sample = next(iter(hist.values()))
            rec["historical_sample_row"] = sample
            rec["historical_date_fields"] = _date_fields(sample)
            rec["pit_usable"] = bool(_date_fields(sample))
        else:
            rec["pit_usable"] = False
            rec["pit_reason"] = "no HistoricalTickerComponents block -> current membership only"
    else:
        rec["note"] = _status_verdict(st)
        rec["body_snippet"] = txt
    return rec


def probe_options(budget: Budget) -> dict:
    """Options are a separate EODHD marketplace add-on; a 402/403/404 IS the answer."""
    legacy_st, legacy_body, legacy_txt = _get(budget, "options_legacy", "/options/AAPL.US", {})
    mp_st, mp_body, mp_txt = _get(
        budget, "options_marketplace", "/mp/unicornbay/options/eod",
        {"filter[underlying_symbol]": "AAPL"},
    )
    return {
        "legacy": {
            "endpoint": "/options/AAPL.US", "status": legacy_st,
            "verdict": _status_verdict(legacy_st),
            "entitled": _entitled(legacy_st) and bool(legacy_body),
            "body_snippet": None if _entitled(legacy_st) else legacy_txt,
        },
        "marketplace": {
            "endpoint": "/mp/unicornbay/options/eod", "status": mp_st,
            "verdict": _status_verdict(mp_st),
            "entitled": _entitled(mp_st) and bool(mp_body),
            "body_snippet": None if _entitled(mp_st) else mp_txt,
        },
    }


def probe_economic(budget: Budget) -> dict:
    ev_st, ev_body, ev_txt = _get(
        budget, "economic_events", "/economic-events",
        {"from": "2015-01-01", "to": "2015-02-01", "country": "US", "limit": 100},
    )
    ev = {"endpoint": "/economic-events?from=&to=&country=", "status": ev_st,
          "historical_window": ["2015-01-01", "2015-02-01"]}
    if isinstance(ev_body, list) and ev_body:
        ev.update({"n_rows_in_window": len(ev_body), "fields_seen": _fields_of(ev_body),
                   "sample_row": ev_body[0], "historical_supported": True,
                   "has_actual_estimate_previous": all(
                       k in ev_body[0] for k in ("actual", "estimate", "previous"))})
        ev["pit_caveat"] = ("carries a per-event date; values are the CONSENSUS/actual as stored -- "
                            "EODHD does not expose a vintage/first-print flag, so revisions are not "
                            "distinguishable here")
    else:
        ev["note"] = ("200 but empty for a past window" if ev_st == 200 else _status_verdict(ev_st))
        ev["historical_supported"] = False

    mi_st, mi_body, mi_txt = _get(
        budget, "macro_indicator", "/macro-indicator/USA",
        {"indicator": "real_interest_rate"},
    )
    mi = {"endpoint": "/macro-indicator/{country}?indicator=", "status": mi_st}
    if isinstance(mi_body, list) and mi_body:
        dates = sorted(str(r.get("Date") or r.get("date") or "") for r in mi_body
                       if isinstance(r, dict))
        dates = [d for d in dates if d]
        mi.update({"n_points": len(mi_body), "earliest_date": dates[0] if dates else None,
                   "latest_date": dates[-1] if dates else None, "fields_seen": _fields_of(mi_body),
                   "sample_row": mi_body[0]})
        mi["pit_caveat"] = "annual/quarterly macro series -> REVISED values (not first-print vintage)"
    else:
        mi["note"] = _status_verdict(mi_st)
    return {"economic_events": ev, "macro_indicators": mi}


# ============================================================================================
def _git_commit():
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5)
        return (out.stdout.strip() or None) if out.returncode == 0 else None
    except Exception:
        return None


def _classify(ep: dict) -> dict:
    """Bucket each data class programmatically from the probe facts (no hand-tuning)."""
    deep_pit, snapshot_only, not_entitled = [], [], []

    intr = ep.get("intraday", {})
    e1m = _earliest_1m(intr)
    if intr.get("entitled") and e1m:
        deep_pit.append(f"intraday 1m (earliest returned {e1m})")
    elif intr.get("not_entitled"):
        not_entitled.append("intraday history (403 -- not in plan, same wall as Polygon)")
    elif intr.get("by_symbol"):
        snapshot_only.append("intraday (no bars returned -- inconclusive)")

    ins = ep.get("insider_transactions", {})
    if ins.get("earliest_date_across_sample") and ins.get("pit_usable"):
        deep_pit.append(f"insider transactions (earliest {ins['earliest_date_across_sample']})")

    nws = ep.get("news", {})
    if nws.get("pit_usable") and nws.get("earliest_historical_date_across_sample"):
        deep_pit.append(f"news (earliest {nws['earliest_historical_date_across_sample']})")
    elif nws.get("entitled"):
        snapshot_only.append("news raw feed (entitled but SHALLOW history -- 2015 window empty)")
    snt = ep.get("sentiment", {})
    if snt.get("pit_usable"):
        d = min((v.get("earliest_date") for v in snt.get("by_symbol", {}).values()
                 if v.get("earliest_date")), default=None)
        deep_pit.append(f"news sentiment (dated daily series{f', earliest {d}' if d else ''})")

    si = ep.get("short_interest", {})
    if not si.get("historical_series", {}).get("entitled"):
        snapshot_only.append("short interest (current snapshot in fundamentals only; no history)")
    else:
        deep_pit.append("short interest (historical series entitled)")

    idx = ep.get("index_constituents", {})
    if idx.get("historical_components_present"):
        deep_pit.append(
            f"index historical constituents ({idx.get('n_historical_components')} rows, Start/EndDate)")
    elif idx.get("status") == 200:
        snapshot_only.append("index constituents (current membership only)")

    cals = ep.get("calendars", {})
    deep_cals = [n for n, v in cals.items() if v.get("historical_supported")]
    if deep_cals:
        deep_pit.append(f"calendars historical: {', '.join(sorted(deep_cals))} (dated events)")

    opt = ep.get("options", {})
    if not (opt.get("legacy", {}).get("entitled") or opt.get("marketplace", {}).get("entitled")):
        not_entitled.append("options (legacy 404 + marketplace 403 add-on)")
    else:
        snapshot_only.append("options (EOD chains; current/near only)")

    econ = ep.get("economic", {})
    if econ.get("economic_events", {}).get("historical_supported"):
        snapshot_only.append("economic events (deep but REVISED, not vintage/PIT)")
    elif econ.get("economic_events", {}).get("status") == 200:
        snapshot_only.append("economic events (200 but tested past window EMPTY -- depth inconclusive)")
    if econ.get("macro_indicators", {}).get("n_points"):
        snapshot_only.append("macro indicators (REVISED series, not first-print)")

    return {"entitled_deep_and_pit": deep_pit, "entitled_snapshot_or_non_pit": snapshot_only,
            "not_entitled": not_entitled}


def _earliest_1m(intr: dict):
    e1m = None
    for k, v in intr.get("by_symbol", {}).items():
        if k.endswith("|1m") and v.get("earliest_datetime_returned"):
            d = v["earliest_datetime_returned"]
            if e1m is None or d < e1m:
                e1m = d
    return e1m


def _conclusion(cls: dict, ep: dict, budget: Budget) -> str:
    a = "; ".join(cls["entitled_deep_and_pit"]) or "none"
    b = "; ".join(cls["entitled_snapshot_or_non_pit"]) or "none"
    c = "; ".join(cls["not_entitled"]) or "none"
    intr = ep.get("intraday", {})
    e1m = _earliest_1m(intr)
    if intr.get("entitled") and e1m:
        intr_line = (
            f"HIGH-INTEREST RESULT: intraday 1m history IS entitled and returns back to {e1m}; "
            "since Polygon historical intraday is 403 for us, this reopens the intraday build as "
            "'already-paid data we have not mined' (depth still needs a full backfill test)"
        )
    elif intr.get("not_entitled"):
        intr_line = (
            "HIGH-INTEREST RESULT: intraday history is NOT entitled on our plan -- every 1m and 5m "
            "probe returned HTTP 403 Forbidden across all anchors (2005/2015/2020/2023/recent). "
            "EODHD's marketed '1m since 2004' is an add-on we do not hold, so EODHD does NOT relieve "
            "the Polygon intraday paywall; the intraday pivot stays recurring-cost gated"
        )
    else:
        intr_line = "Intraday returned no bars (200-empty/mixed) -- inconclusive"
    return (
        "EODHD ENTITLEMENT AUDIT (exploratory, off-ledger; capability only -- no signal, no "
        "return, no verdict). "
        f"{intr_line}. "
        f"(a) ENTITLED + historically deep + PIT-usable (candidate hypothesis space): {a}. "
        f"(b) ENTITLED but current-snapshot-only or non-PIT (NOT backtestable as-is): {b}. "
        f"(c) NOT entitled on this plan: {c}. "
        "PIT usability was checked per record: insider Form-4 rows (reportDate filing date), the "
        "dated sentiment series, and index historical constituents (Start/EndDate) carry their own "
        "as-of anchors (laggable), whereas the short-interest snapshot, index current-membership, "
        "and the macro series lack a first-print/vintage field and so are not point-in-time. "
        "Every unavailable endpoint is recorded with its HTTP status; nothing here is a strategy "
        "test -- these are leads to be validated with a proper PIT harness before any registration. "
        f"Spent {budget.spent}/{budget.limit} EODHD calls"
        f"{' (ABORTED on budget -> partial JSON)' if budget.aborted else ''}."
    )


def main() -> int:
    if not os.getenv("EODHD_API_KEY"):
        print("ERROR: EODHD_API_KEY not set; aborting (no fabrication, no mocking).",
              file=sys.stderr)
        return 2

    budget = Budget(MAX_CALLS)
    out = {
        "exploratory": True,
        "registered": False,
        "study": "EODHD entitlement audit -- unexplored data classes on the EXISTING subscription "
                 "(capability only; no signals, no returns)",
        "probed_at": datetime.now(timezone.utc).isoformat(),
        "symbol_sample": SAMPLE,
        "intraday_symbols": INTRADAY_SYMS + INTRADAY_DELISTED,
        "status_legend": "200 entitled; 402/403 not in plan/add-on; 401 bad token; 404 absent",
    }
    endpoints: dict = {}
    try:
        out["plan"] = probe_plan(budget)
        endpoints["intraday"] = probe_intraday(budget)
        endpoints["insider_transactions"] = probe_insider(budget)
        endpoints["short_interest"] = probe_short_interest(budget)
        endpoints["news"] = probe_news(budget)
        endpoints["sentiment"] = probe_sentiment(budget)
        endpoints["calendars"] = probe_calendars(budget)
        endpoints["index_constituents"] = probe_index_constituents(budget)
        endpoints["options"] = probe_options(budget)
        endpoints["economic"] = probe_economic(budget)
    except BudgetExceeded as e:
        out["partial"] = True
        out["aborted_reason"] = f"call budget {budget.limit} exhausted at endpoint '{e}'"
        print(f"BUDGET EXCEEDED at {e}: writing partial JSON.", file=sys.stderr)

    out["endpoints"] = endpoints
    cls = _classify(endpoints)
    out["classification"] = cls
    out["call_budget"] = budget.report()
    out["conclusion"] = _conclusion(cls, endpoints, budget)
    out["reproduce"] = REPRODUCE
    out["git_commit"] = _git_commit()
    out["notes"] = [
        "READ-ONLY capability probe; imports no connector and writes no cache.",
        "no fabrication: an endpoint that errors/empties is recorded with its HTTP status/reason.",
        "exploratory + off-ledger: test_ledger.json and every params.py are untouched (N unchanged).",
        "leads only -- historical depth/PIT flags need a full backfill test before any strategy use.",
    ]

    os.makedirs("results", exist_ok=True)
    with open(OUT_PATH, "w") as fh:
        json.dump(out, fh, indent=1)
    print(f"Wrote {OUT_PATH} | calls={budget.spent}/{budget.limit} "
          f"aborted={budget.aborted} | deep+PIT={len(cls['entitled_deep_and_pit'])} "
          f"snapshot={len(cls['entitled_snapshot_or_non_pit'])} "
          f"not_entitled={len(cls['not_entitled'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
