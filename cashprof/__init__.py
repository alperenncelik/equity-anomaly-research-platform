"""cashprof/ -- EXPLORATORY, OFF-LEDGER Cash-Based Operating Profitability (CbOP).

A sanity check of a CbOP factor (Ball, Gerakos, Linnainmaa & Nikolaev 2016) on the
2015+ survivorship-free sample, to decide whether the signal is ALIVE and genuinely
market-neutral BEFORE spending on Sharadar for a powered, registered test.

THIS IS NOT A REGISTERED TRIAL. There is no frozen registered params.py here, nothing
touches results/test_ledger.json, the trial ledger is NOT incremented, and there is NO
GO/NO-GO/DSR gate (`EXPLORATORY = True`, `REGISTERED = False` in params.py). A powered,
pre-registered CbOP test on Sharadar would be a separate, registered effort.

OFFLINE / dev-only: never imported by the scheduler or the live pipeline. Mirrors the
FROZEN qualfactor GP harness for comparability (dollar- + sector-neutral quintile L/S,
PIT-correct aligned market beta) but copies the minimal logic rather than importing from
or modifying qualfactor/ (which stays untouched). CbOP is a mechanistically different
signal -- it strips working-capital accruals from operating profitability.
"""
