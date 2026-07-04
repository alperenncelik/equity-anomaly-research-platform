"""test_pit_membership.py -- OFFLINE tests for the PIT-membership gate. Network-free:
synthetic snapshot JSONs in a tmp dir.
"""

from __future__ import annotations

import json
import os

from pituniverse.membership import load_arm


def _snap(tmp, qend, eff, members):
    d = {"quarter_end": qend, "effective_for_quarter_start": eff, "members": members}
    with open(os.path.join(tmp, f"{qend}.json"), "w") as fh:
        json.dump(d, fh)


def _seed(tmp):
    # snapshot dated 2015-06-30 effective for 2015-Q3 (from 2015-07-01)
    _snap(
        tmp,
        "2015-06-30",
        "2015-07-01",
        [
            {"code": "AAA", "tier": 1, "delisted": False},
            {"code": "DEAD", "tier": 1, "delisted": True},
            {"code": "MID", "tier": 2, "delisted": False},
        ],
    )
    # snapshot dated 2015-09-30 effective for 2015-Q4 (from 2015-10-01): DEAD drops out
    _snap(
        tmp,
        "2015-09-30",
        "2015-10-01",
        [
            {"code": "AAA", "tier": 1, "delisted": False},
            {"code": "BBB", "tier": 1, "delisted": False},
            {"code": "MID", "tier": 3, "delisted": False},
        ],
    )


def test_effective_for_mapping_no_lookahead(tmp_path):
    _seed(str(tmp_path))
    S = load_arm(str(tmp_path), "S")
    # before the first effective date -> no members (pre-universe)
    assert S.members_on("2015-06-15") == frozenset()
    # in 2015-Q3 -> governed by the 2015-06-30 snapshot
    assert S.is_member("AAA", "2015-08-15")
    assert S.is_member("DEAD", "2015-08-15")  # delisted included in arm S
    # in 2015-Q4 -> governed by the 2015-09-30 snapshot; DEAD gone, BBB in
    assert S.is_member("BBB", "2015-11-01")
    assert not S.is_member("DEAD", "2015-11-01")


def test_arm_B_excludes_delisted(tmp_path):
    _seed(str(tmp_path))
    B = load_arm(str(tmp_path), "B")
    assert B.is_member("AAA", "2015-08-15")
    assert not B.is_member("DEAD", "2015-08-15")  # survivor-only control drops delisted


def test_arm_D_includes_lower_tiers(tmp_path):
    _seed(str(tmp_path))
    S = load_arm(str(tmp_path), "S")
    D = load_arm(str(tmp_path), "D")
    assert not S.is_member("MID", "2015-08-15")  # tier2 not in S (tier1 only)
    assert D.is_member("MID", "2015-08-15")  # tier2 in D
    assert "MID" in D.all_names() and "MID" not in S.all_names()


def test_all_names_union(tmp_path):
    _seed(str(tmp_path))
    S = load_arm(str(tmp_path), "S")
    assert S.all_names() == {"AAA", "DEAD", "BBB"}
