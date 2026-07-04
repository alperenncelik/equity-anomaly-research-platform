# Contributing

## Dev setup

```bash
python -m venv venv && source venv/bin/activate
make install-dev
cp .env.example .env        # fill in keys for live work; offline tests need none
```

If you rename or move the project folder, recreate the venv
(`python -m venv venv && make install-dev`) or rely on the module-invoking
Makefile: the `venv/bin/black`/`ruff`/`pytest` console scripts carry a stale
absolute-path shebang after a rename, so the Makefile invokes them as
`$(PY) -m <tool>` instead.

## Workflow

- `make test` — offline suite (pytest; `tests/live/` excluded). Must stay green.
- `make lint` — ruff (the CI-enforced linter). Must pass.
- `make format` — ruff `--fix` + black (apply before committing).
- `make test-live` — opt-in; hits real APIs and sends a Telegram message.
- `make run` — start the scheduler.

Optional: `pip install pre-commit && pre-commit install` to run ruff/black and
secret/whitespace guards on every commit (`.pre-commit-config.yaml`).

## Golden rules

1. **Additive, not rewrites.** New interfaces/adapters; preserve behavior and
   keep all existing tests green; the offline pipeline must stay PASS.
2. **No fabricated data / LLM-produced numbers.** Unimplemented sources report
   unavailable. Numbers come from pure code.
3. **Native floats / JSON-safe state.** Anything written to graph state must be a
   native Python float (numpy scalars break the Redis checkpoint); undefined →
   `None`, never NaN/inf.
4. **DI everywhere.** Pass dependencies in; the only hidden state is documented
   singletons.
5. **Config through `config/settings.py`.** Don't sprinkle `os.getenv`; add a
   typed field and read it from settings.
6. **Move files with `git mv`** (preserve history) and update imports.
7. **Research discipline is house law.** Backtest pass/fail bars are
   pre-registered in a committed `params.py` BEFORE the first run and never
   moved after results; registered `params.py` files stay byte-identical; the
   trial ledger (`results/test_ledger.json`) increments at registration and a
   GO requires DSR >= 0.95; stopping rules are binding (no sweeps, no re-runs
   after a FAIL). See `CLAUDE.md` rule 3 and `docs/research/dsr-rule.md`.

## Testing conventions

- Tests live in `tests/` and are pytest-collected; network/credential suites
  live in `tests/live/` and are excluded from CI (`-m 'not live' --ignore=tests/live`).
- Unit suites use a `check(name, ok, detail)` helper that asserts, so failures
  fail pytest. Inject synthetic data/fakes — no network.
- Add tests for new logic in the same PR.

## Commits

Conventional commits, one logical change per commit, e.g.:

```
feat(risk): covariance-based portfolio VaR
fix(analytics): guard zero-equity in total_return
docs(ai): document feature provider registry
```

Never commit `.env`, `venv/`, or `*.db` (all gitignored). The CI and pre-commit
secret guards are a backstop, not a substitute for care.

## Extending the platform

See **[docs/platform/cookbooks.md](docs/platform/cookbooks.md)** for step-by-step recipes:
add a data provider, add a broker, add a feature provider or agent.
