"""pituniverse/membership.py -- PIT-membership gate for backtests. Loads the committed
quarterly snapshots (data/universes/{Q}.json) and answers, for a given arm, whether a name
is a member of the snapshot EFFECTIVE for a given date (snapshot dated Q is effective for
Q+1; no look-ahead). Pure + network-free; deterministic.

Arms (survivorship-delta experiment, docs/research/survivorship-delta-experiment-2026-07.md):
  S -> tier1, delisted INCLUDED (survivorship-free)
  B -> tier1, delisted EXCLUDED (survivorship-biased control: names still listed today)
  D -> tiers 1+2+3, delisted INCLUDED (breadth diagnostic)
"""

from __future__ import annotations

import bisect
import glob
import json
import os

ARM_TIERS = {"S": {1}, "B": {1}, "D": {1, 2, 3}}
ARM_SURVIVORS_ONLY = {"S": False, "B": True, "D": False}


def load_tiers(snapshot_dir: str, tiers, survivors_only: bool = False) -> "ArmMembership":
    """Build an ArmMembership for an arbitrary set of tiers (e.g. {1, 2}) from the snapshot
    JSONs. Generalizes load_arm (which only exposes the fixed S/B/D arms) -- used by lowvol
    (PIT tier1+2). Same effective-for-quarter semantics; no look-ahead."""
    tiers = set(tiers)
    entries: list[tuple[str, frozenset]] = []
    for f in glob.glob(os.path.join(snapshot_dir, "*.json")):
        d = json.load(open(f))
        eff = d.get("effective_for_quarter_start")
        if not eff:
            continue
        members = frozenset(
            m["code"]
            for m in d["members"]
            if m["tier"] in tiers and (not survivors_only or not m.get("delisted"))
        )
        entries.append((str(eff), members))
    entries.sort(key=lambda e: e[0])
    return ArmMembership(entries)


def load_arm(snapshot_dir: str, arm: str) -> "ArmMembership":
    """Build an ArmMembership for `arm` from the snapshot JSONs in snapshot_dir."""
    if arm not in ARM_TIERS:
        raise ValueError(f"unknown arm {arm!r}; expected one of {sorted(ARM_TIERS)}")
    tiers = ARM_TIERS[arm]
    survivors_only = ARM_SURVIVORS_ONLY[arm]
    entries: list[tuple[str, frozenset]] = []
    for f in glob.glob(os.path.join(snapshot_dir, "*.json")):
        d = json.load(open(f))
        eff = d.get("effective_for_quarter_start")
        if not eff:
            continue
        members = frozenset(
            m["code"]
            for m in d["members"]
            if m["tier"] in tiers and (not survivors_only or not m.get("delisted"))
        )
        entries.append((str(eff), members))
    entries.sort(key=lambda e: e[0])
    return ArmMembership(entries)


class ArmMembership:
    def __init__(self, entries: list[tuple[str, frozenset]]) -> None:
        self._eff = [e for e, _ in entries]
        self._mem = [m for _, m in entries]

    def members_on(self, date_iso: str) -> frozenset:
        """Members of the snapshot EFFECTIVE for `date_iso` (latest effective_from <= date).
        Empty before the first snapshot's effective date."""
        i = bisect.bisect_right(self._eff, str(date_iso)) - 1
        return self._mem[i] if i >= 0 else frozenset()

    def is_member(self, name: str, date_iso: str) -> bool:
        return name in self.members_on(date_iso)

    def all_names(self) -> set:
        """Union of members across all effective periods (the candidate universe to fetch)."""
        out: set = set()
        for m in self._mem:
            out |= m
        return out
