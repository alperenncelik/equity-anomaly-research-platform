"""
scripts/audit_ml_observations.py — OFFLINE, READ-ONLY audit of the ML training set.

Reports, per strategy, how many CLOSED observations exist and how many the
training-set data-sanity filter (ml.dataset._is_trainable) would EXCLUDE, bucketed
by reason, with the offending obs_ids listed — so a human can review before any
model card is trained/exported.

Read-only by default (no network, no broker, no writes). With --write it records
each row's reason into ml_observations.excluded_reason for AUDIT provenance only
(NULL for trainable rows); it NEVER deletes a row and never gates training — the
read-time filter in ml.dataset stays the source of truth.

Usage:
    python scripts/audit_ml_observations.py            # print the report
    python scripts/audit_ml_observations.py --db X.db  # audit a specific journal
    python scripts/audit_ml_observations.py --write     # also stamp excluded_reason
"""

from __future__ import annotations

import argparse
import json

from ml.dataset import SanityPolicy, _is_trainable


def audit_observations(observations: list[dict], policy: SanityPolicy) -> dict:
    """Pure: evaluate the data-sanity filter over CLOSED rows and summarize.

    Returns a JSON-safe report; also carries per-row (obs_id, strategy, reason)
    decisions so a --write pass can stamp provenance without re-deciding."""
    per_strategy: dict[str, dict] = {}
    decisions: list[dict] = []
    for o in observations:
        if o.get("status") != "closed":
            continue
        strat = o.get("strategy") or "unknown"
        trainable, reason = _is_trainable(o, policy)
        decisions.append({"obs_id": o.get("obs_id"), "strategy": strat, "reason": reason})
        s = per_strategy.setdefault(
            strat, {"closed": 0, "trainable": 0, "excluded": 0, "by_reason": {}, "excluded_ids": []}
        )
        s["closed"] += 1
        if trainable:
            s["trainable"] += 1
        else:
            s["excluded"] += 1
            s["by_reason"][reason] = s["by_reason"].get(reason, 0) + 1
            s["excluded_ids"].append(o.get("obs_id"))

    totals = {
        "closed": sum(s["closed"] for s in per_strategy.values()),
        "trainable": sum(s["trainable"] for s in per_strategy.values()),
        "excluded": sum(s["excluded"] for s in per_strategy.values()),
    }
    return {
        "policy": {
            "min_entry_price": policy.min_entry_price,
            "max_abs_return": policy.max_abs_return,
            "quarantine_tickers": sorted(policy.quarantine_tickers),
            "quarantine_obs_ids": sorted(policy.quarantine_obs_ids),
        },
        "per_strategy": per_strategy,
        "totals": totals,
        "decisions": decisions,
    }


def _format(report: dict) -> str:
    lines = ["ML training-set data-sanity audit (read-time filter is source of truth)"]
    lines.append(f"policy: {json.dumps(report['policy'])}")
    t = report["totals"]
    lines.append(f"TOTAL closed={t['closed']} trainable={t['trainable']} excluded={t['excluded']}")
    for strat, s in sorted(report["per_strategy"].items()):
        lines.append(
            f"  [{strat}] closed={s['closed']} trainable={s['trainable']} "
            f"excluded={s['excluded']} by_reason={json.dumps(s['by_reason'])}"
        )
        if s["excluded_ids"]:
            lines.append(f"    excluded obs_ids: {', '.join(map(str, s['excluded_ids']))}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Audit ML observations against the data-sanity filter."
    )
    ap.add_argument("--db", default=None, help="journal DB path (default: configured singleton)")
    ap.add_argument(
        "--write",
        action="store_true",
        help="stamp ml_observations.excluded_reason (audit only; never deletes rows)",
    )
    args = ap.parse_args(argv)

    from analytics.trade_journal import TradeJournal, get_journal

    journal = TradeJournal(db_path=args.db) if args.db else get_journal()
    policy = SanityPolicy.from_settings()
    report = audit_observations(journal.export_observations(), policy)
    print(_format(report))

    if args.write:
        n = 0
        for d in report["decisions"]:
            # NULL for trainable rows, the reason string for excluded ones.
            journal.set_excluded_reason(d["obs_id"], d["reason"] or None)
            n += 1
        print(f"[--write] stamped excluded_reason on {n} closed observation(s) (no rows deleted).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
