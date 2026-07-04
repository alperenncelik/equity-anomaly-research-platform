"""peadbt/ — OFFLINE, dev-only EVENT-DRIVEN PEAD backtest (base-edge, EPS-surprise
only), parallel to backtest/ (pairs) and statarb/ (PCA residual reversal).

Proof-of-edge question: does the RAW EPS-surprise Post-Earnings Announcement Drift
signal have NET-OF-COST edge? No fundamental/sentiment filters, no ML — just the
signed surprise. NEVER imported by the scheduler; the live pipeline and existing
strategies are untouched.

Data: earnings events from EODHDClient.get_earnings_history (EPS only — the audit
confirmed the feed carries no revenue), prices from Polygon get_closes_asof
(point-in-time). Surprise math + honesty gates are REUSED verbatim from
strategies.pead_strategy (not reimplemented), so the backtest can only trade what
the live strategy would deem tradable.
"""
