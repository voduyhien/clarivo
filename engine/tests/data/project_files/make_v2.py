"""Write the version-2 project folder that every later Clarivo must still open (ADR-0008).

Version 2 adds measurement sessions, the workflow position of each room, and a session id and
fingerprint on measurements. Run once::

    uv run python tests/data/project_files/make_v2.py

It refuses to overwrite: the committed folder is the file an engineer may still have on disk.
"""

import dataclasses
import importlib.util
import sys
import uuid
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType

from clarivo.adapters.sqlite_repo.folder import ProjectFolder
from clarivo.application.staleness import fingerprint
from clarivo.domain.room import Project
from clarivo.ports.measurement_store import MeasurementRecord, SessionId
from clarivo.ports.project_state import (
    MeasurementSession,
    RoomConditions,
    WorkflowState,
    WorkflowStep,
)

TARGET = Path(__file__).parent / "v2" / "classroom.clarivo"
SESSION_ID = SessionId(uuid.UUID(int=5))


def _v1() -> ModuleType:
    spec = importlib.util.spec_from_file_location("make_v1", Path(__file__).parent / "make_v1.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def expected_project() -> Project:
    """The project stored in the folder (the same as version 1)."""
    project: Project = _v1().expected_project()
    return project


def expected_session() -> MeasurementSession:
    """The session stored in the folder."""
    return MeasurementSession(
        SESSION_ID,
        expected_project().rooms[0].id,
        datetime(2026, 12, 13, 18, 0, tzinfo=timezone(timedelta(hours=7))),
        "Hiển",
        RoomConditions(doors_open=False, hvac_on=False, occupants=1, notes="buổi tối"),
    )


def expected_record() -> MeasurementRecord:
    """The measurement stored in the folder, in the session, with its fingerprint."""
    record: MeasurementRecord = _v1().expected_record()
    room = expected_project().rooms[0]
    return dataclasses.replace(
        record,
        session_id=SESSION_ID,
        fingerprint=fingerprint(room, record.kind, record.source, record.receivers),
    )


def expected_workflow() -> WorkflowState:
    """The workflow state stored for the room."""
    return WorkflowState(
        expected_project().rooms[0].id,
        WorkflowStep.MEASURE_H,
        datetime(2026, 12, 13, 18, 5, tzinfo=UTC),
    )


def main() -> int:
    """Write the folder."""
    if TARGET.exists():
        sys.stderr.write(f"{TARGET} exists; it is never rewritten\n")
        return 1
    folder = ProjectFolder.create(TARGET, expected_project())
    try:
        folder.add_session(expected_session())
        folder.add(expected_record())
        folder.save_workflow(expected_workflow())
        folder.save_snapshot("before-apply", _v1().SNAPSHOT)
    finally:
        folder.close()
    (TARGET / "reports" / ".keep").write_text("")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
