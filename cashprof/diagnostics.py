"""cashprof/diagnostics.py -- PURE coverage / zero-fill / filing-lag diagnostics.

Computed over the PIT rows the engine actually sees at each rebalance date (membership-
eligible names with a visible t row): OP-input coverage and the fraction of rows on which
OP is computable; how often SG&A and R&D were zero-filled; core-component and deferred-
revenue-long-term availability; the secondary variant's deferred-revenue zero-fill rate;
and the real-filing-date vs proxy-lag split (mirroring the qualfactor proxy-lag diagnostic).
No IO, no network; native-typed and JSON-safe.
"""

from __future__ import annotations

from cashprof.scorers import t_and_prior

_CORE = ("net_receivables", "inventory", "accounts_payable")


def _present(row, field: str) -> bool:
    v = row.get(field) if row else None
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _frac(a: int, b: int) -> float:
    return float(a / b) if b else 0.0


def total_assets_yoy_coverage(fund_panel, membership, universe_tickers, rebalance_dates_iso: list) -> dict:
    """Fraction of PIT name-quarters with total_assets present at BOTH t and t-4 (and the
    t-4 value positive) -- the coverage the YoY asset-growth / investment factor needs."""
    n_rows = 0
    both = 0
    for d_iso in rebalance_dates_iso:
        for tk in universe_tickers:
            if membership is not None and not membership.is_member(tk, d_iso):
                continue
            row_t, row_t4 = t_and_prior(fund_panel, tk, d_iso)
            if row_t is None:
                continue
            n_rows += 1
            if (
                _present(row_t, "total_assets")
                and row_t4 is not None
                and _present(row_t4, "total_assets")
                and float(row_t4["total_assets"]) > 0.0
            ):
                both += 1
    return {
        "n_rows": n_rows,
        "total_assets_at_t_and_t4": both,
        "fraction_total_assets_yoy": _frac(both, n_rows),
    }


def run_diagnostics(fund_panel, membership, universe_tickers, rebalance_dates_iso: list) -> dict:
    """Tally OP/accrual coverage, zero-fill rates, and filing-lag proportions over every
    (rebalance date, eligible ticker) row_t the engine would score."""
    n_rows = 0
    rev_p = cogs_p = 0
    op_computable = 0
    sga_zero = rnd_zero = 0
    core_computable = 0
    deflong_zero = 0
    filing_real = filing_proxy = 0
    acc = {f: 0 for f in (*_CORE, "deferred_revenue_long_term")}

    for d_iso in rebalance_dates_iso:
        for tk in universe_tickers:
            if membership is not None and not membership.is_member(tk, d_iso):
                continue
            row_t, row_t4 = t_and_prior(fund_panel, tk, d_iso)
            if row_t is None:
                continue
            n_rows += 1
            if row_t.get("filing_date_is_proxy"):
                filing_proxy += 1
            else:
                filing_real += 1
            r = _present(row_t, "total_revenue")
            c = _present(row_t, "cost_of_revenue")
            rev_p += int(r)
            cogs_p += int(c)
            for f in (*_CORE, "deferred_revenue_long_term"):
                acc[f] += int(_present(row_t, f))
            if r and c:  # OP computable
                op_computable += 1
                sga_zero += int(not _present(row_t, "sga"))
                rnd_zero += int(not _present(row_t, "research_development"))
                if row_t4 is not None and all(
                    _present(row_t, f) and _present(row_t4, f) for f in _CORE
                ):
                    core_computable += 1
                    if not (
                        _present(row_t, "deferred_revenue_long_term")
                        and _present(row_t4, "deferred_revenue_long_term")
                    ):
                        deflong_zero += 1

    return {
        "n_rows": n_rows,
        "op_inputs_coverage": {
            "total_revenue": _frac(rev_p, n_rows),
            "cost_of_revenue": _frac(cogs_p, n_rows),
        },
        "op_computable_fraction": _frac(op_computable, n_rows),
        "zero_fill_rates": {
            "sga_zero_fill_rate": _frac(sga_zero, op_computable),
            "rnd_zero_fill_rate": _frac(rnd_zero, op_computable),
            "secondary_deferred_rev_long_zero_fill_rate": _frac(deflong_zero, core_computable),
        },
        "accrual_field_coverage": {f: _frac(acc[f], n_rows) for f in acc},
        "core_cbop_computable_fraction": _frac(core_computable, n_rows),
        "filing_date_diagnostics": {
            "real_filing_rows": filing_real,
            "proxy_lag_rows": filing_proxy,
            "real_filing_fraction": _frac(filing_real, n_rows),
            "proxy_lag_fraction": _frac(filing_proxy, n_rows),
        },
    }
