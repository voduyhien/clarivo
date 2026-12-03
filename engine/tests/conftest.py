"""Root pytest configuration for the Clarivo engine tests."""

from pathlib import Path

import pytest

pytest_plugins = ("pytester",)

# Bench tests drive real loudspeakers; they live here and must never run in CI (CLAUDE.md §5, §6).
HARDWARE_TESTS_DIR = Path(__file__).resolve().parent / "hardware"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark every test under ``tests/hardware/`` as ``hardware``, even if its author forgot.

    Safety net so that ``pytest -m "not hardware"`` (the CI selection) can never pick up a
    bench test.
    """
    for item in items:
        if HARDWARE_TESTS_DIR in item.path.resolve().parents:
            item.add_marker(pytest.mark.hardware)
