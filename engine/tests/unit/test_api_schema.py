"""The JSON Schema of the API, committed for the UI to generate its types from (task 3.2)."""

import json
from pathlib import Path
from typing import Any

import pytest

from clarivo.api import catalog
from clarivo.api.schema_export import API_METHODS, SCHEMA_PATH, api_schema, main, render

REPO_ROOT = Path(__file__).resolve().parents[3]


def _schema() -> Any:
    """The schema as plain JSON, as the UI reads it."""
    return json.loads(render())


def _resolve(schema: Any, ref: Any) -> object:
    pointer = ref["$ref"]
    assert pointer.startswith("#/$defs/")
    return schema["$defs"][pointer.removeprefix("#/$defs/")]


def test_the_committed_schema_is_up_to_date() -> None:
    committed = json.loads((REPO_ROOT / SCHEMA_PATH).read_text(encoding="utf-8"))

    assert committed == api_schema(), "run: cd engine && uv run clarivo-schema"


def test_every_method_is_described_with_its_access() -> None:
    schema = _schema()
    methods = schema["methods"]

    assert sorted(methods) == sorted(spec.name for spec in API_METHODS)
    for spec in API_METHODS:
        entry = methods[spec.name]
        assert entry["access"] == spec.access.value
        assert entry["summary"] == spec.summary
        assert _resolve(schema, entry["params"]) is not None
        assert _resolve(schema, entry["result"]) is not None


def test_notifications_are_described() -> None:
    schema = _schema()
    notes = schema["notifications"]

    assert sorted(notes) == sorted(catalog.NOTIFICATIONS)
    for entry in notes.values():
        assert _resolve(schema, entry["params"]) is not None


def test_method_names_are_unique() -> None:
    names = [spec.name for spec in API_METHODS]

    assert len(names) == len(set(names))


def test_main_writes_and_checks_the_file(tmp_path: Path) -> None:
    target = tmp_path / "api.schema.json"

    assert main([str(target)]) == 0
    assert json.loads(target.read_text(encoding="utf-8")) == api_schema()
    assert main(["--check", str(target)]) == 0

    target.write_text("{}", encoding="utf-8")
    assert main(["--check", str(target)]) == 1


def test_check_of_a_missing_file_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--check", str(tmp_path / "none.json")]) == 1
    assert "clarivo-schema" in capsys.readouterr().err
