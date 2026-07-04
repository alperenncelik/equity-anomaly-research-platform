# Developer workflow. Override the interpreter with: make PY=python3
VENV ?= venv
PY   ?= $(VENV)/bin/python
PIP  ?= $(VENV)/bin/pip
# Invoke tools as modules via $(PY): the venv/bin/* console scripts carry a
# hardcoded shebang that breaks if the project folder is renamed/moved, but
# $(PY) -m still works. See CONTRIBUTING.md (Dev setup).
RUFF ?= $(PY) -m ruff
BLACK ?= $(PY) -m black

.PHONY: help install install-dev test test-live lint format run clean

help:
	@echo "Targets:"
	@echo "  install      install runtime deps (requirements.txt)"
	@echo "  install-dev  install dev+runtime deps (requirements-dev.txt)"
	@echo "  test         run the offline test suite (pytest; live excluded)"
	@echo "  test-live    run the live connectivity suite (hits real APIs/Telegram)"
	@echo "  lint         ruff check (the CI-enforced linter)"
	@echo "  format       ruff --fix + black (apply formatting)"
	@echo "  run          start the trading scheduler (entrypoint)"
	@echo "  clean        remove caches"

install:
	$(PIP) install -r requirements.txt

install-dev:
	$(PIP) install -r requirements-dev.txt

test:
	$(PY) -m pytest

# Live suite is opt-in: it makes real API calls and sends a Telegram message.
test-live:
	$(PY) tests/live/test_all.py

lint:
	$(RUFF) check .

format:
	$(RUFF) check --fix .
	$(BLACK) .

run:
	$(PY) scheduler.py

clean:
	rm -rf .pytest_cache .ruff_cache .coverage
	find . -path ./venv -prune -o -name __pycache__ -exec rm -rf {} +
