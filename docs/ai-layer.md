# AI reasoning layer

The AI layer reasons over a **precomputed, authoritative** `FeatureSet`. It
selects/justifies within hard caps and never computes or invents numbers used for
sizing or risk.

## FeatureSet (`ai/features.py`)

A typed, namespaced structure assembled by a pure builder from already-computed
outputs:

- Required namespaces: `technical` (pairs), `event` (pead), `fundamental`,
  `macro`, `risk`.
- Optional slots: `sentiment`, `options`, `insider` — `None` until a provider
  supplies them.

`build_feature_set(...)` coerces everything to native floats / JSON-safe values;
absent inputs become empty blocks or `None` (never fabricated). `to_dict()`,
`available_blocks()`, `unavailable_blocks()` support prompts and serialization.

## Feature provider registry (`ai/providers/`)

`FeatureProvider` Protocol: `name`, `slot`, `available()`, `features_for(ctx)`.
The registry aggregates **only** providers that are available and yield a
non-None block; unavailable/broken providers and absent blocks are omitted.

Built-ins (`sentiment`, `options`, `insider`) are currently **inert**:
`available()` returns False and `features_for()` raises rather than fabricate,
until a real backend + `FEATURE_*_ENABLED` flag exist. Each documents its
intended source.

## Agents

- `agents/portfolio_agent` assembles the FeatureSet (+ available optional blocks)
  and the PEAD prompt frames figures as precomputed/authoritative: select & size
  within caps, name unavailable blocks. Pairs are sized deterministically; PEAD
  falls back to equal-weight if the LLM response is unusable; the risk engine
  re-validates everything.
- `agents/research_agent` accepts an optional FeatureSet with the same framing
  (None at the research stage; topology unchanged).

To add a provider or agent, see [cookbooks](cookbooks.md#add-a-feature-provider-or-agent).
