.PHONY: help setup check fmt lint type arch test test-hw ui-check

help:
	@echo "make setup    - install engine deps (uv)"
	@echo "make check    - everything CI runs (format check, lint, mypy, import-linter, tests)"
	@echo "make fmt      - auto-format"
	@echo "make test-hw  - bench tests with real hardware (manual only)"

setup:
	cd engine && uv sync --all-extras

fmt:
	cd engine && uv run ruff format . && uv run ruff check . --fix

lint:
	cd engine && uv run ruff format --check . && uv run ruff check .

type:
	cd engine && uv run mypy src tests

arch:
	cd engine && uv run lint-imports

test:
	cd engine && uv run pytest -m "not hardware"

test-hw:
	cd engine && uv run pytest -m hardware -p no:cacheprovider

ui-check:
	@if [ -f ui/package.json ]; then cd ui && npm run check; else echo "ui/ not created yet"; fi

check: lint type arch test ui-check
	@echo "✅ all checks passed"
