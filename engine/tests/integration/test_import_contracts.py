"""Prove that every import-linter contract actually catches a deliberate violation (ADR-0001).

Each case copies the real ``src/clarivo`` tree and the real ``pyproject.toml`` into a temporary
directory, plants one violating module, and runs ``lint-imports`` in a subprocess with that
directory first on ``PYTHONPATH``. The real source tree is never modified.
"""

import os
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

import pytest

ENGINE_DIR = Path(__file__).resolve().parents[2]
SOURCE_PACKAGE_DIR = ENGINE_DIR / "src" / "clarivo"
PYPROJECT_PATH = ENGINE_DIR / "pyproject.toml"

# Generous: lint-imports builds the import graph of a small tree in about a second.
LINT_IMPORTS_TIMEOUT_S = 60


@dataclass(frozen=True, slots=True)
class Violation:
    """A deliberate rule break and the contract that must report it."""

    case_id: str
    contract_name: str
    module_path: str
    source: str


VIOLATIONS = (
    Violation(
        case_id="layers",
        contract_name="Layered architecture (ADR-0001)",
        module_path="domain/_violation.py",
        source="import clarivo.application\n",
    ),
    Violation(
        case_id="api-adapters-independent",
        contract_name="API and adapters are independent",
        module_path="api/_violation.py",
        source="import clarivo.adapters\n",
    ),
    Violation(
        case_id="pure-core-no-io",
        contract_name="Pure core has no I/O libraries",
        module_path="dsp/_violation.py",
        source="import asyncio\n",
    ),
    Violation(
        case_id="domain-no-numpy",
        contract_name="Domain is free of numerical libraries",
        module_path="domain/_violation.py",
        source="import numpy\n",
    ),
    Violation(
        case_id="cli-no-adapters",
        contract_name="CLI reaches adapters only through bootstrap (review 0.1 A4)",
        module_path="cli/_violation.py",
        source="import clarivo.adapters\n",
    ),
    Violation(
        case_id="nothing-imports-cli",
        contract_name="Only the CLI entry point imports clarivo.cli (gate 0 review)",
        module_path="domain/_violation.py",
        source="import clarivo.cli\n",
    ),
)


def _contract_names_in_pyproject() -> set[str]:
    with PYPROJECT_PATH.open("rb") as config_file:
        config = tomllib.load(config_file)
    return {contract["name"] for contract in config["tool"]["importlinter"]["contracts"]}


def _lint_imports_executable() -> str:
    executable = shutil.which("lint-imports", path=str(Path(sys.executable).parent))
    assert executable is not None, "lint-imports must be installed in the test environment"
    return executable


def _copy_project(destination: Path) -> Path:
    shutil.copytree(
        SOURCE_PACKAGE_DIR,
        destination / "clarivo",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    config_path = destination / "pyproject.toml"
    shutil.copyfile(PYPROJECT_PATH, config_path)
    return config_path


def _run_lint_imports(root: Path, config_path: Path) -> subprocess.CompletedProcess[str]:
    environment = {**os.environ, "PYTHONPATH": str(root)}
    return subprocess.run(
        [_lint_imports_executable(), str(config_path), "--no-cache", "--no-logo"],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=LINT_IMPORTS_TIMEOUT_S,
        check=False,
    )


def test_every_contract_has_a_violation_case() -> None:
    assert {violation.contract_name for violation in VIOLATIONS} == _contract_names_in_pyproject()


def test_unmodified_copy_keeps_every_contract(tmp_path: Path) -> None:
    config_path = _copy_project(tmp_path)

    result = _run_lint_imports(tmp_path, config_path)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("violation", VIOLATIONS, ids=lambda violation: violation.case_id)
def test_contract_reports_deliberate_violation(tmp_path: Path, violation: Violation) -> None:
    config_path = _copy_project(tmp_path)
    (tmp_path / "clarivo" / violation.module_path).write_text(violation.source, encoding="utf-8")

    result = _run_lint_imports(tmp_path, config_path)

    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert f"{violation.contract_name} BROKEN" in output, output
