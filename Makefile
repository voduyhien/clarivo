.PHONY: help setup check fmt lint type arch test coverage test-hw spike mockups ui-check

help:
	@echo "make setup    - install engine deps (uv, all extras) and enable git hooks"
	@echo "make check    - everything CI runs (format check, lint, mypy, import-linter, tests, coverage gate)"
	@echo "make fmt      - auto-format"
	@echo "make test-hw  - bench tests with real hardware (manual only)"
	@echo "make spike    - format check, lint, types and tests of spike/ (no hardware)"
	@echo "make mockups  - check the UI mockups against the design system (task 3.1)"

setup:
	cd engine && uv sync --all-extras
	git config core.hooksPath .githooks

fmt:
	cd engine && uv run ruff format . && uv run ruff check . --fix
	$(SPIKE_RUN) ruff format . && uv run --project ../engine ruff check . --fix

lint:
	cd engine && uv run ruff format --no-cache --check . && uv run ruff check --no-cache .

type:
	cd engine && uv run mypy src tests

arch:
	cd engine && uv run lint-imports

test:
	cd engine && uv run pytest -m "not hardware"

# Coverage >= 90 % for each pure package separately (CLAUDE.md §5). Uses the .coverage file
# written by `make test`; adapters, api and cli are not gated.
COVERAGE_GATED_PACKAGES := domain dsp model application
COVERAGE_MIN_PERCENT := 90

coverage:
	cd engine && for pkg in $(COVERAGE_GATED_PACKAGES); do \
		echo "coverage gate: clarivo.$$pkg"; \
		uv run coverage report --include="*/clarivo/$$pkg/*" --fail-under=$(COVERAGE_MIN_PERCENT) || exit 1; \
	done

test-hw:
	cd engine && uv run pytest -m hardware -p no:cacheprovider

# spike/ (Phase 1 bench scripts) runs in the engine's environment; its safety code is tested too.
SPIKE_RUN := cd spike && uv run --project ../engine

spike:
	$(SPIKE_RUN) ruff format --no-cache --check .
	$(SPIKE_RUN) ruff check --no-cache .
	$(SPIKE_RUN) mypy bench tests
	$(SPIKE_RUN) pytest -m "not hardware"

# UI mockups (task 3.1): the checker runs in the engine's environment, like spike/.
MOCKUPS_RUN := cd ui/mockups && uv run --project ../../engine

mockups:
	$(MOCKUPS_RUN) ruff format --no-cache --check .
	$(MOCKUPS_RUN) ruff check --no-cache .
	$(MOCKUPS_RUN) mypy check_mockups.py tests
	$(MOCKUPS_RUN) pytest -p no:cacheprovider
	$(MOCKUPS_RUN) python check_mockups.py .

ui-check:
	@if [ -f ui/package.json ]; then cd ui && npm run check; else echo "ui/ not created yet"; fi

check: lint type arch test coverage spike mockups ui-check
	@echo "✅ all checks passed"
