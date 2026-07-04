"""peadmc/walkforward.py -- walk-forward for C2 (peadmc/params.py, ledger #11, N=11).

Geometry: rolling IS(252) -> embargo(5) -> OOS(126), step 126 (statarb generate_folds; peadbt
runs no embargo, peadmc honors EMBARGO_DAYS=5). Entry-date fold attribution (an event belongs to
its ENTRY fold; its full hold is attributed there, no double count -- disjoint OOS blocks by
entry date). Per fold the 4-combo grid (hold x threshold) is swept on IS ONLY by the LONG-book
net Sharpe; the IS-best combo is evaluated once on OOS.

HEADLINE = HEDGED-LONG: the OOS long-only book + a beta-1 SPY short overlay (peadbt.hedged_equity)
-> the primary stitched curve and verdict. The GROSS-of-cost hedged curve is stitched alongside
(the gross-to-net gap IS the finding). Reported-only SECONDARIES: dollar-neutral (1/2 long + 1/2
short) and short-hedged (short book + SPY), borrow disclosed UNMODELLED. A 2x-spread/2x-k ADV
stress column and the participation-cap binding stats are reported. Regime gate + DSR: the driver.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import date

from analytics import metrics as M
from peadbt.market_adjusted import trailing_beta
from peadbt.shortbook import apply_borrow_haircut, gross_side_notional, per_dollar_returns
from peadbt.walkforward import daily_profit_factor, hedged_equity, net_exposure_series
from peadmc.costs import ADVCostModel
from peadmc.engine import PeadMcBacktester
from peadmc.params import (
    ADV_PARTICIPATION_CAP,
    BETA_GATE_ABS,
    BORROW_BPS_HEADLINE,
    DEFAULT_GRID,
    EMBARGO_DAYS,
    HALF_SPREAD_BPS,
    IMPACT_K_BPS,
    IMPACT_STRESS_MULT,
    MARKET_TICKER,
    MAX_DD_BOUND,
    MAX_GROSS_EXPOSURE,
    NOTIONAL_PCT,
    SPREAD_STRESS_MULT,
    STEP_DAYS,
    TEST_DAYS,
    THRESHOLDS,
    TRAIN_DAYS,
)
from statarb.walkforward import generate_folds

HOLD_BUFFER_DAYS = 5


def evaluate_verdict(stats: dict, max_dd: float = MAX_DD_BOUND) -> dict:
    """Stitched-OOS actuals -> PASS/FAIL vs the 5 PRE-REGISTERED bars (NET of the ADV model).
    None fails. The DSR >= 0.95 gate is applied separately by the driver at N=11."""
    checks: list[dict] = []

    def add(name, actual, direction, threshold):
        if actual is None:
            ok = False
        elif direction == ">":
            ok = actual > threshold
        elif direction == "<=":
            ok = actual <= threshold
        else:  # "abs<"
            ok = abs(actual) < threshold
        checks.append(
            {
                "name": name,
                "actual": actual,
                "direction": direction,
                "threshold": threshold,
                "passed": bool(ok),
            }
        )

    add("OOS net Sharpe", stats.get("net_sharpe"), *THRESHOLDS["net_sharpe"])
    add("OOS profit factor", stats.get("profit_factor"), *THRESHOLDS["profit_factor"])
    add(
        "Positive OOS windows %",
        stats.get("pct_positive_windows"),
        *THRESHOLDS["pct_positive_windows"],
    )
    add("Max drawdown (net)", stats.get("max_drawdown"), "<=", max_dd)
    add("|aligned beta vs market|", stats.get("aligned_beta"), "abs<", BETA_GATE_ABS)
    return {"checks": checks, "go": all(c["passed"] for c in checks)}


def _stitch(
    capital: float, segments: list[tuple[list[str], list[float]]]
) -> tuple[list[str], list[float]]:
    """Dollar-additive stitch (mirrors peadbt): sum per-ISO-date $ increments across folds into one
    curve seeded at `capital`. Overlapping hold-tails of disjoint trade sets simply add."""
    daily: dict[str, float] = {}
    for dates, equity in segments:
        if not dates:
            continue
        prev = capital
        for i, d in enumerate(dates):
            daily[str(d)] = daily.get(str(d), 0.0) + (equity[i] - prev)
            prev = equity[i]
    sdates = sorted(daily)
    eq: list[float] = []
    run = capital
    for d in sdates:
        run += daily[d]
        eq.append(run)
    return sdates, eq


@dataclass
class FoldOut:
    fold: dict
    best_params: dict
    is_metric: float | None
    oos: dict

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PeadMcWFResult:
    grid: list[dict]
    train_days: int
    test_days: int
    step_days: int
    embargo_days: int
    folds: list[FoldOut] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    stitched_summary: dict = field(default_factory=dict)  # HEADLINE hedged-long (net)
    gross_summary: dict = field(default_factory=dict)  # hedged-long GROSS-of-cost
    participation: dict = field(default_factory=dict)
    secondaries: dict = field(default_factory=dict)
    stress: dict = field(default_factory=dict)
    param_stability: dict = field(default_factory=dict)
    verdict: dict = field(default_factory=dict)
    stitched_dates: list[str] = field(default_factory=list)
    stitched_equity_net: list[float] = field(default_factory=list)
    stitched_equity_gross: list[float] = field(default_factory=list)
    stitched_net_return: list[float] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["folds"] = [f.to_dict() for f in self.folds]
        return d


class PeadMcWalkForward:
    def __init__(
        self,
        market_data,
        events,
        tier_of,
        adv_of,
        *,
        benchmark=MARKET_TICKER,
        grid=None,
        capital=100_000.0,
        borrow_bps=BORROW_BPS_HEADLINE,
    ):
        self.md = market_data
        self.events = list(events)
        self.tier_of = tier_of
        self.adv_of = adv_of
        self.benchmark = benchmark
        self.grid = grid if grid is not None else list(DEFAULT_GRID)
        self.capital = float(capital)
        self.borrow_bps = float(borrow_bps)
        self.cost = ADVCostModel(
            half_spread_bps=HALF_SPREAD_BPS,
            impact_k_bps=IMPACT_K_BPS,
            participation_cap=ADV_PARTICIPATION_CAP,
        )
        self._spy_memo: dict[str, float | None] = {}

    # -- SPY prices ------------------------------------------------------------
    def _spy_close(self, d: str) -> float | None:
        if d not in self._spy_memo:
            try:
                cl = self.md.get_closes_asof(self.benchmark, date.fromisoformat(str(d)[:10]), 5)
                self._spy_memo[d] = float(cl[-1]) if cl else None
            except Exception:
                self._spy_memo[d] = None
        return self._spy_memo[d]

    def _spy_returns(self, dates: list[str]) -> list[float]:
        out: list[float] = []
        for i in range(1, len(dates)):
            a, b = self._spy_close(dates[i - 1]), self._spy_close(dates[i])
            out.append((b / a - 1.0) if (a and b and a > 0) else 0.0)
        return out

    # -- one engine run --------------------------------------------------------
    def _engine(self, events, combo, side_filter, cost=None) -> object:
        return PeadMcBacktester(
            self.md,
            events,
            cost or self.cost,
            self.tier_of,
            self.adv_of,
            surprise_threshold=combo["threshold"],
            hold_days=combo["hold"],
            notional_pct=NOTIONAL_PCT,
            capital=self.capital,
            benchmark=self.benchmark,
            side_filter=side_filter,
            max_gross_exposure=MAX_GROSS_EXPOSURE,
        )

    def _run_block(self, events, combo, lo, hi, side_filter, cost=None):
        end = min(len(self.dates) - 1, hi + combo["hold"] + HOLD_BUFFER_DAYS)
        return self._engine(events, combo, side_filter, cost=cost).run(
            self.dates[lo], self.dates[end]
        )

    def _events_in(self, lo, hi):
        return [e for e, idx in self._assigned if lo <= idx <= hi]

    # -- hedged-long overlay on a long-only book -------------------------------
    def _hedge(self, res) -> tuple[list[float], list[float]]:
        dd = res.dates
        exp = net_exposure_series(dd, res.round_trips)
        spc = [self._spy_close(d) for d in dd]
        heq_net = hedged_equity(dd, res.equity_net, exp, spc, self.capital)
        heq_gross = hedged_equity(dd, res.equity_gross, exp, spc, self.capital)
        return heq_net, heq_gross

    def run(self, start, end, max_dd=MAX_DD_BOUND) -> PeadMcWFResult:
        from backtest.engine import business_days

        self.dates = [str(x) for x in business_days(start, end)]
        bdates = business_days(start, end)
        # entry-date fold attribution: each event's global entry index, ONCE
        self._assigned = []
        for e in self.events:
            idx = PeadMcBacktester._entry_index(e.report_date, e.before_market, bdates)
            if idx is not None and idx < len(bdates) - 1:
                self._assigned.append((e, idx))
        folds, skipped = generate_folds(
            bdates, start, TRAIN_DAYS, TEST_DAYS, STEP_DAYS, EMBARGO_DAYS
        )
        out = PeadMcWFResult(
            grid=list(self.grid),
            train_days=TRAIN_DAYS,
            test_days=TEST_DAYS,
            step_days=STEP_DAYS,
            embargo_days=EMBARGO_DAYS,
            skipped=list(skipped),
        )
        if not folds:
            out.verdict = evaluate_verdict({}, max_dd)
            return out

        seg_net, seg_gross = [], []  # headline hedged-long
        seg_dn, seg_sh = [], []  # secondaries
        seg_stress = []  # 2x-cost headline
        stress_cost = ADVCostModel(
            half_spread_bps=HALF_SPREAD_BPS,
            impact_k_bps=IMPACT_K_BPS,
            participation_cap=ADV_PARTICIPATION_CAP,
            spread_mult=SPREAD_STRESS_MULT,
            impact_mult=IMPACT_STRESS_MULT,
        )
        part_agg = {"n_opened": 0, "n_capped": 0, "no_adv": 0, "parts": []}

        for fold in folds:
            is_ev = self._events_in(fold.is_start_idx, fold.is_end_idx)
            oos_ev = self._events_in(fold.oos_start_idx, fold.oos_end_idx)
            # IS sweep on the LONG book net Sharpe
            best = None
            for order, combo in enumerate(self.grid):
                r = self._run_block(is_ev, combo, fold.is_start_idx, fold.is_end_idx, "long")
                metric = r.summary.get("sharpe")
                s = metric if isinstance(metric, (int, float)) else float("-inf")
                cand = (s, -order, combo, metric)
                if best is None or cand[:2] > best[:2]:
                    best = cand
            combo, is_metric = best[2], best[3]

            lo, hi = fold.oos_start_idx, fold.oos_end_idx
            lng = self._run_block(oos_ev, combo, lo, hi, "long")
            sht = self._run_block(oos_ev, combo, lo, hi, "short")
            heq_net, heq_gross = self._hedge(lng)
            seg_net.append((lng.dates, heq_net))
            seg_gross.append((lng.dates, heq_gross))
            # stress headline (2x cost long book, same hedge)
            lng_s = self._run_block(oos_ev, combo, lo, hi, "long", cost=stress_cost)
            heq_s, _ = self._hedge(lng_s)
            seg_stress.append((lng_s.dates, heq_s))
            # secondaries
            seg_dn.append(self._dollar_neutral_seg(lng, sht))
            seg_sh.append(self._short_hedged_seg(sht))
            # participation stats from the headline (long) book
            part_agg["n_opened"] += lng.summary["n_opened"]
            part_agg["n_capped"] += lng.summary["n_capped"]
            part_agg["no_adv"] += lng.summary["skipped"].get("no_adv", 0)
            part_agg["parts"].extend([t["participation"] for t in lng.round_trips])

            out.folds.append(
                FoldOut(
                    fold=fold.to_dict(),
                    best_params=dict(combo),
                    is_metric=is_metric,
                    oos={
                        "long_net_sharpe": lng.summary.get("sharpe"),
                        "long_gross_sharpe": (lng.summary.get("gross") or {}).get("sharpe"),
                        "n_long": lng.summary.get("n_round_trips"),
                        "n_short": sht.summary.get("n_round_trips"),
                        "pct_capped": lng.summary.get("pct_capped"),
                    },
                )
            )

        self._aggregate(out, seg_net, seg_gross, seg_stress, seg_dn, seg_sh, part_agg, max_dd)
        return out

    # -- secondary segments ----------------------------------------------------
    def _dollar_neutral_seg(self, lng, sht) -> tuple[list[str], list[float]]:
        # 1/2 long + 1/2 short (net-zero $), borrow on the short half only
        dl, dsh = lng.dates, sht.dates
        dates = sorted(set(dl) | set(dsh))
        lmap = dict(
            zip(
                dl,
                per_dollar_returns(
                    dl, lng.equity_net, gross_side_notional(dl, lng.round_trips, "long")
                ),
            )
        )
        smap = dict(
            zip(
                dsh,
                per_dollar_returns(
                    dsh, sht.equity_net, gross_side_notional(dsh, sht.round_trips, "short")
                ),
            )
        )
        eq, run = [], self.capital
        for i, d in enumerate(dates):
            r = 0.5 * lmap.get(d, 0.0) + 0.5 * smap.get(d, 0.0)
            borrow = 0.5 * (self.borrow_bps / 1e4) / M.TRADING_DAYS
            run *= 1.0 + r - borrow
            eq.append(run)
        return dates, eq

    def _short_hedged_seg(self, sht) -> tuple[list[str], list[float]]:
        dd = sht.dates
        exp = net_exposure_series(dd, sht.round_trips)  # negative (short)
        spc = [self._spy_close(d) for d in dd]
        heq = hedged_equity(dd, sht.equity_net, exp, spc, self.capital)
        gs = gross_side_notional(dd, sht.round_trips, "short")
        return dd, apply_borrow_haircut(dd, heq, gs, self.borrow_bps)

    # -- aggregate -------------------------------------------------------------
    def _summ(self, dates, eq) -> dict:
        if len(eq) < 2:
            return {}
        seeded = [self.capital] + eq
        ret = M.daily_return(seeded)
        spy = self._spy_returns([dates[0]] + dates) if dates else []
        return {
            "net_sharpe": M.sharpe(ret),
            "net_return": M.total_return(seeded),
            "max_drawdown": M.max_drawdown(seeded),
            "profit_factor": daily_profit_factor(seeded),
            "sortino": M.sortino(ret),
            "aligned_beta": trailing_beta(list(ret), list(spy)),
        }

    def _aggregate(self, out, seg_net, seg_gross, seg_stress, seg_dn, seg_sh, part_agg, max_dd):
        dn, en = _stitch(self.capital, seg_net)
        _, eg = _stitch(self.capital, seg_gross)
        out.stitched_dates, out.stitched_equity_net, out.stitched_equity_gross = dn, en, eg
        s = self._summ(dn, en)
        # per-fold positive windows (headline hedged-long net return per fold)
        pos = 0
        for seg in seg_net:
            dd, eq = seg
            if eq and (eq[-1] / self.capital - 1.0) > 0.0:
                pos += 1
        s["pct_positive_windows"] = 100.0 * pos / len(seg_net) if seg_net else None
        s["n_windows"] = len(seg_net)
        s["n_oos_days"] = len(dn)
        out.stitched_summary = s
        out.stitched_net_return = [float(x) for x in M.daily_return([self.capital] + en)]
        g = self._summ(dn, eg)
        out.gross_summary = {
            "gross_sharpe": g.get("net_sharpe"),
            "gross_return": g.get("net_return"),
            "gross_max_drawdown": g.get("max_drawdown"),
            "gross_to_net_return_gap": (g.get("net_return") or 0.0) - (s.get("net_return") or 0.0),
            "gross_to_net_sharpe_gap": (g.get("net_sharpe") or 0.0) - (s.get("net_sharpe") or 0.0),
        }
        pin = part_agg["parts"]
        out.participation = {
            "n_opened": part_agg["n_opened"],
            "n_capped": part_agg["n_capped"],
            "pct_capped": (
                (100.0 * part_agg["n_capped"] / part_agg["n_opened"])
                if part_agg["n_opened"]
                else None
            ),
            "n_skipped_no_adv": part_agg["no_adv"],
            "avg_participation": (sum(pin) / len(pin)) if pin else None,
            "max_participation": max(pin) if pin else None,
            "cap": ADV_PARTICIPATION_CAP,
        }
        sd, se = _stitch(self.capital, seg_stress)
        out.stress = {"cost_2x": self._summ(sd, se)}
        ddn, edn = _stitch(self.capital, seg_dn)
        dsh, esh = _stitch(self.capital, seg_sh)
        out.secondaries = {
            "dollar_neutral": {**self._summ(ddn, edn), "note": "reported only; NEVER the headline"},
            "short_hedged": {
                **self._summ(dsh, esh),
                "note": "reported only; borrow UNMODELLED (tier2/3 HTB)",
            },
        }
        out.param_stability = {
            k: {
                str(a): int(b)
                for a, b in sorted(
                    Counter(f.best_params.get(k) for f in out.folds).items(),
                    key=lambda kv: str(kv[0]),
                )
            }
            for k in ("hold", "threshold")
        }
        out.verdict = evaluate_verdict(out.stitched_summary, max_dd)
