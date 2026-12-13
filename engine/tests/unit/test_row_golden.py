"""The JSON of measurement, session and workflow rows never changes silently (review S5)."""

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

from clarivo.adapters.sqlite_repo import folder as folder_module
from clarivo.adapters.sqlite_repo import schema
from clarivo.application.serialization import from_json
from clarivo.ports.measurement_store import MeasurementKind
from clarivo.ports.project_state import WorkflowStep

DATA = Path(__file__).parents[1] / "data" / "project_files"
REMEDY = "the stored row format changed: add a file version with a migration, then a new golden"


def _maker() -> ModuleType:
    spec = importlib.util.spec_from_file_location("make_rows", DATA / "make_rows_golden.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _golden() -> Any:
    path = DATA / f"rows_v{schema.SCHEMA_VERSION}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_the_folder_writes_exactly_the_golden_json() -> None:
    assert _maker().golden_rows() == _golden(), REMEDY


def test_the_golden_json_reads_back() -> None:
    golden = _golden()
    maker = _maker()
    for stored, record in zip(golden["measurements"], maker.golden_records(), strict=True):
        assert MeasurementKind(stored["kind"]) is record.kind
        data = from_json(folder_module._RecordData, stored["data"])
        assert data == folder_module._record_data(record), REMEDY
    for stored, session in zip(golden["sessions"], maker.golden_sessions(), strict=True):
        session_data = from_json(folder_module._SessionData, stored)
        assert session_data == folder_module._session_data(session), REMEDY
    for stored, state in zip(golden["workflow"], maker.golden_workflows(), strict=True):
        workflow_data = from_json(folder_module._WorkflowData, stored)
        assert workflow_data == folder_module._workflow_data(state), REMEDY


def _tags(value: object) -> set[str]:
    if isinstance(value, dict):
        own = {value["type"]} if isinstance(value.get("type"), str) else set()
        return own.union(*(_tags(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(*(_tags(v) for v in value))
    return set()


def test_the_golden_rows_cover_every_kind_class_step_and_optional_field() -> None:
    golden = _golden()
    assert {m["kind"] for m in golden["measurements"]} == {k.value for k in MeasurementKind}
    assert {w["current_step"] for w in golden["workflow"]} == {s.name for s in WorkflowStep}
    assert _tags(golden) == {
        "ZoneSource",
        "OutputSource",
        "TalkerSource",
        "LobeReceiver",
        "MicAtSeat",
        "MicAtPoint",
        "MicAtTalkerReference",
    }
    rows = [m["data"] for m in golden["measurements"]] + golden["sessions"] + golden["workflow"]
    for table in ("measurements", "sessions", "workflow"):
        some = golden[table] if table != "measurements" else [m["data"] for m in golden[table]]
        keys = set().union(*(row.keys() for row in some))
        unset = {k for k in keys if all(row.get(k) is None for row in some)}
        assert not unset, f"{table}: no golden row sets {sorted(unset)}"
    conditions = [s["conditions"] for s in golden["sessions"]]
    assert all(any(c[k] is not None for c in conditions) for k in conditions[0])
    assert rows
