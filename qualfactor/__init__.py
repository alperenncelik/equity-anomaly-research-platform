"""qualfactor -- OFFLINE pre-registered test of the gross-profitability quality
cross-section (Novy-Marx 2013), program family test #12. Reads the Phase-A PIT
fundamentals data layer (fundpanel/) and the survivorship-free pituniverse
membership; dollar- + sector-neutral quintile book, monthly rebalance, walk-forward
verdict vs the frozen bars in qualfactor/params.py under the Deflated-Sharpe rule.

Infrastructure only: additive and OFFLINE -- never imported by the scheduler or the
live pipeline. See docs/research/edge-research-log.md (registration section) and
docs/research/dsr-rule.md.
"""
