# Program rule: Deflated Sharpe Ratio (anti-p-hacking)

Six families plus two replications have now been pre-registered and tested (zero
survivors; see [`RESEARCH_SUMMARY.md`](RESEARCH_SUMMARY.md) and
[`edge-research-log.md`](edge-research-log.md) sections 1-11). Every additional test
raises the chance that some future "winner" is a multiple-testing artifact. From now on the
program corrects for that explicitly.

## The rule

Every future pre-registered verdict **must report the Deflated Sharpe Ratio (DSR)** (Bailey
& Lopez de Prado 2014; `stats/deflated_sharpe.py`), computed against the running trial count
in [`../results/test_ledger.json`](../../results/test_ledger.json) **at registration time**.
A **GO additionally requires DSR >= 0.95.**

- **Inputs:** the strategy's OOS returns give the per-observation Sharpe, skewness,
  kurtosis, and `T` (number of OOS observations); `N` = the ledger's trial count; the
  cross-trial Sharpe dispersion is estimated from the ledger's recorded Sharpes (never
  fabricated).
- **The ledger increments at REGISTRATION, not at result time.** You cannot register ten
  variants, report only the one that worked, and dodge the penalty -- all ten are already in
  `N`. A newly registered family counts itself (registering the Kth family means `N = K`).
- **Sharpe is per-observation** in the DSR functions: de-annualize first
  (`sr_per_obs = sr_annual / sqrt(periods_per_year)`).

## Current state

`results/test_ledger.json` is initialized honestly from the log: **8 completed
pre-registered family tests** (sections 1-4, 8-11; sections 5-7 are section-4 robustness
sub-analyses and do not count). The next registered family therefore uses **N = 9**.

This is a disclosure-and-discipline rule, not a strategy change: it constrains how future
GO verdicts are earned, and leaves every recorded section 1-11 verdict unchanged.
