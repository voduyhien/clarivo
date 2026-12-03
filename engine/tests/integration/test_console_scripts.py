"""Every console script in pyproject.toml must point at a real callable (gate 0 review)."""

import importlib
import tomllib
from pathlib import Path

import pytest

PYPROJECT_PATH = Path(__file__).resolve().parents[2] / "pyproject.toml"


def _scripts() -> dict[str, str]:
    with PYPROJECT_PATH.open("rb") as config_file:
        scripts: dict[str, str] = tomllib.load(config_file)["project"].get("scripts", {})
    return scripts


@pytest.mark.parametrize(("name", "target"), sorted(_scripts().items()))
def test_console_script_target_is_callable(name: str, target: str) -> None:
    module_name, _, attribute = target.partition(":")

    module = importlib.import_module(module_name)

    assert callable(getattr(module, attribute, None)), f"{name} -> {target}"
