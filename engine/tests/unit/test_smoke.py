"""Smoke test: the package skeleton exists, imports cleanly and ships type information."""

import importlib
from pathlib import Path

import pytest

import clarivo

# Every package listed in CLAUDE.md §2 (plus the composition root).
SKELETON_MODULES = (
    "clarivo.domain",
    "clarivo.dsp",
    "clarivo.model",
    "clarivo.ports",
    "clarivo.application",
    "clarivo.adapters",
    "clarivo.adapters.audio_dvs",
    "clarivo.adapters.tesira_ttp",
    "clarivo.adapters.shure_mxa",
    "clarivo.adapters.sqlite_repo",
    "clarivo.adapters.sim",
    "clarivo.api",
    "clarivo.cli",
    "clarivo.bootstrap",
)


@pytest.mark.parametrize("module_name", SKELETON_MODULES)
def test_module_imports_and_documents_its_responsibility(module_name: str) -> None:
    module = importlib.import_module(module_name)

    assert module.__doc__ is not None
    assert module.__doc__.strip()


def test_package_has_version() -> None:
    assert clarivo.__version__


def test_package_ships_py_typed_marker() -> None:
    package_dir = Path(clarivo.__file__).parent

    assert (package_dir / "py.typed").is_file()
