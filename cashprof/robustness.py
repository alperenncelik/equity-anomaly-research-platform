"""cashprof/robustness.py -- PURE sub-period / 2022-regime robustness of the phase-2 study.

EXPLORATORY, OFF-LEDGER. Partitions the phase-2 DAILY out-of-sample long-short return rows
(never the ~34 quarterly aggregates) by each fold's test_end date, and recomputes net
Sharpe, aligned |beta| (same daily rows vs SPY), max drawdown (from the partition's daily
equity curve), % positive windows and observation counts per partition. A fold is NEVER
split: all of a fold's daily rows go to the same partition as the fold.

Partitions (disjoint A/B cover ALL folds; 2022 is a strict subset of B):
  A     = folds with test_end <= 2020-12-31
  B     = folds with test_end >= 2021-01-01
  2022  = folds with test_end in calendar 2022 (the known bear)

PRE-DECLARED descriptive criteria (magnitudes only; NOT registration/DSR gates) -- raw OP is
"robust on 2015+" iff ALL hold, else "fragile / sample-dependent":
  1. net Sharpe > 0 in BOTH sub-period A and sub-period B;
  2. aligned |beta| < 0.10 in BOTH sub-periods;
  3. 2022 net return > -0.15;
  4. |2022 max drawdown| <= 1.5 x |full-sample max drawdown|.

No IO, no network; native-typed / JSON-safe. The full-sample block is read straight from the
engine summary so the reconciliation guard can prove the cuts reuse the identical engine.
"""

from __future__ import annotations

from analytics import metrics as M
from cashprof.engine import _aligned_beta, _compound, _f

# ── partition boundaries + pre-declared criteria (fixed BEFORE running) ────────
A_TEST_END_MAX = "2020-12-31"
B_TEST_END_MIN = "2021-01-01"
REGIME_2022 = ("2022-01-01", "2022-12-31")

CRITERIA = {
    "net_sharpe_positive_both_subperiods": "net Sharpe > 0 in BOTH A and B",
    "aligned_abs_beta_below_0_10_both": "aligned |beta| < 0.10 in BOTH A and B",
    "y2022_net_return_above_neg_0_15": "2022 net return > -0.15",
    "y2022_maxdd_within_1_5x_full": "|2022 maxDD| <= 1.5 x |full-sample maxDD|",
    "note": "Descriptive exploratory bands only; not registration gates.",
}
BETA_ABS_MAX = 0.10
Y2022_NET_RETURN_FLOOR = -0.15
Y2022_MAXDD_MULTIPLE = 1.5


class ReconciliationError(Exception):
    """Raised when the robustness full-sample recap does not match the phase-2 study."""


def assign_folds(folds: list) -> dict:
    """Partition folds by test_end into A / B / 2022 / full (whole folds, never split)."""
    a = [f for f in folds if f["test_end"] <= A_TEST_END_MAX]
    b = [f for f in folds if f["test_end"] >= B_TEST_END_MIN]
    y = [f for f in folds if REGIME_2022[0] <= f["test_end"] <= REGIME_2022[1]]
    return {"A": a, "B": b, "2022": y, "full": list(folds)}


def partition_invariants(folds: list, parts: dict) -> dict:
    """Assert-friendly set algebra: A and B disjoint + cover all folds; 2022 subset of B."""
    ids = lambda fs: {f["fold"] for f in fs}  # noqa: E731
    a, b, y, full = ids(parts["A"]), ids(parts["B"]), ids(parts["2022"]), ids(folds)
    return {
        "A_union_B_covers_all": (a | b) == full,
        "A_intersect_B_empty": len(a & b) == 0,
        "y2022_subset_of_B": y.issubset(b),
        "n_folds_A": len(a),
        "n_folds_B": len(b),
        "n_folds_2022": len(y),
        "n_folds_full": len(full),
    }


def _daily_rows(res, fold_subset) -> tuple[list, list]:
    """The (daily_net, daily_market) rows of a fold subset, sliced from the OOS series by
    each fold's [test_start, test_end] dates -- the same slicing the engine uses for fold
    returns, so a fold's daily rows are contiguous and never split across partitions."""
    idx = {d: i for i, d in enumerate(res.dates)}
    net: list = []
    mkt: list = []
    for f in fold_subset:
        lo = idx.get(f["test_start"])
        hi = idx.get(f["test_end"])
        if lo is None or hi is None:
            continue
        net.extend(res.daily_net_return[lo : hi + 1])
        mkt.extend(res.market_return[lo : hi + 1])
    return net, mkt


def _equity_from_returns(returns: list) -> list:
    """Daily equity curve (base 1.0) compounding the partition's daily net returns.
    A non-finite return contributes no move (the position was carried)."""
    eq = [1.0]
    for r in returns:
        eq.append(eq[-1] * (1.0 + r) if r == r else eq[-1])
    return eq


def partition_block(res, fold_subset: list, *, is_full: bool = False) -> dict:
    """Metrics for one partition from its DAILY rows. The FULL block is read from the engine
    summary (identical to phase-2) so the reconciliation guard is meaningful."""
    if is_full:
        s = res.summary
        return {
            "net_sharpe": s.get("net_sharpe"),
            "aligned_beta": s.get("aligned_beta"),
            "aligned_abs_beta": s.get("aligned_abs_beta"),
            "max_drawdown": s.get("max_drawdown"),
            "net_return": M.total_return(res.equity_net),
            "pct_positive_windows": s.get("pct_positive_windows"),
            "n_days": s.get("n_days"),
            "n_folds": s.get("n_folds"),
        }
    net, mkt = _daily_rows(res, fold_subset)
    beta = _aligned_beta(net, mkt)
    fold_rets = [f.get("net_return") for f in fold_subset if f.get("net_return") is not None]
    pos = sum(1 for r in fold_rets if r > 0.0)
    return {
        "net_sharpe": M.sharpe(net),
        "aligned_beta": beta,
        "aligned_abs_beta": abs(beta) if beta is not None else None,
        "max_drawdown": M.max_drawdown(_equity_from_returns(net)),
        "net_return": _compound(net),
        "pct_positive_windows": _f(100.0 * pos / len(fold_rets)) if fold_rets else None,
        "n_days": len(net),
        "n_folds": len(fold_subset),
    }


def strategy_blocks(res) -> dict:
    """A / B / 2022 / full blocks + partition invariants for one strategy's result."""
    parts = assign_folds(res.folds)
    return {
        "sub_period_A": partition_block(res, parts["A"]),
        "sub_period_B": partition_block(res, parts["B"]),
        "regime_2022": partition_block(res, parts["2022"]),
        "full_sample": partition_block(res, parts["full"], is_full=True),
        "partition_invariants": partition_invariants(res.folds, parts),
    }


def _close(a, b, tol: float) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(float(a) - float(b)) <= tol


def reconcile_full(full_block: dict, phase2_raw_op: dict, tol: float = 1e-10) -> None:
    """Guard: the robustness full-sample recap for raw OP MUST equal the phase-2 study's
    raw_op block (Sharpe, aligned beta, max drawdown, n_folds). Raise ReconciliationError
    (so the caller writes NOTHING) on any mismatch beyond tolerance."""
    mismatches = []
    for key in ("net_sharpe", "aligned_beta", "max_drawdown"):
        if not _close(full_block.get(key), phase2_raw_op.get(key), tol):
            mismatches.append(f"{key}: robustness={full_block.get(key)} phase2={phase2_raw_op.get(key)}")
    if int(full_block.get("n_folds") or -1) != int(phase2_raw_op.get("n_folds") or -2):
        mismatches.append(f"n_folds: robustness={full_block.get('n_folds')} phase2={phase2_raw_op.get('n_folds')}")
    if mismatches:
        raise ReconciliationError(
            "raw-OP full-sample recap does not match phase-2 within tol="
            f"{tol}: {'; '.join(mismatches)}"
        )


def evaluate_op_criteria(op_blocks: dict) -> tuple[bool, dict]:
    """Apply the four pre-declared descriptive criteria to the raw-OP blocks (magnitudes)."""
    a, b = op_blocks["sub_period_A"], op_blocks["sub_period_B"]
    y, full = op_blocks["regime_2022"], op_blocks["full_sample"]
    c1 = (
        a["net_sharpe"] is not None and a["net_sharpe"] > 0.0
        and b["net_sharpe"] is not None and b["net_sharpe"] > 0.0
    )
    c2 = (
        a["aligned_abs_beta"] is not None and a["aligned_abs_beta"] < BETA_ABS_MAX
        and b["aligned_abs_beta"] is not None and b["aligned_abs_beta"] < BETA_ABS_MAX
    )
    c3 = y["net_return"] is not None and y["net_return"] > Y2022_NET_RETURN_FLOOR
    c4 = (
        y["max_drawdown"] is not None and full["max_drawdown"] is not None
        and abs(y["max_drawdown"]) <= Y2022_MAXDD_MULTIPLE * abs(full["max_drawdown"])
    )
    checks = {
        "net_sharpe_positive_both_subperiods": bool(c1),
        "aligned_abs_beta_below_0_10_both": bool(c2),
        "y2022_net_return_above_neg_0_15": bool(c3),
        "y2022_maxdd_within_1_5x_full": bool(c4),
    }
    return bool(c1 and c2 and c3 and c4), checks
