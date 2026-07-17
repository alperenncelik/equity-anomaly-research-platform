"""surprise/ -- EXPLORATORY, off-ledger reduced multi-metric earnings-surprise study.

Tests the parts of a multi-metric earnings-surprise composite (H3) that are implementable on
EXISTING data, to decide whether buying analyst-consensus data (FMP/Finnhub/IBES) for the full
version is justified. NOT a registered trial; no DSR / GO-NO-GO; ledger untouched. Reuses the
peadbt/peadmc event-driven harness (announcement dates, ~60-day hold, the realistic ADV cost
model) and fundpanel; qualfactor/ is never touched.

Data reality (see the coverage diagnostic): EODHD provides NO revenue consensus, so the
revenue-surprise leg (SURGE) is ~unavailable and the composite reduces to the gross-profit
surprise (SUGP). Whether the implementable SUGP leg shows a cost-surviving edge distinct from
EPS-PEAD is what decides if consensus data is worth buying.
"""
