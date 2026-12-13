"""Contracts of ``SessionStore`` and ``WorkflowStateStore``: in memory and the project folder."""

import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol

import pytest

from clarivo.adapters.memory_store.project_state import (
    InMemorySessionStore,
    InMemoryWorkflowStateStore,
)
from clarivo.adapters.sqlite_repo.folder import ProjectFolder
from clarivo.domain.room import Project, ProjectId, RoomId
from clarivo.domain.units import UnitSystem
from clarivo.ports.errors import InvalidPortValueError
from clarivo.ports.measurement_store import SessionId
from clarivo.ports.project_state import (
    MeasurementSession,
    RoomConditions,
    SessionStore,
    WorkflowState,
    WorkflowStateStore,
    WorkflowStep,
)

ROOM = RoomId(uuid.uuid4())
HANOI = timezone(timedelta(hours=7))


class _Both(SessionStore, WorkflowStateStore, Protocol):
    pass


class _Memory:
    def __init__(self) -> None:
        self._sessions = InMemorySessionStore()
        self._workflow = InMemoryWorkflowStateStore()
        self.add_session = self._sessions.add_session
        self.list_sessions = self._sessions.list_sessions
        self.load_workflow = self._workflow.load_workflow
        self.save_workflow = self._workflow.save_workflow


def _folder(tmp_path: Path) -> ProjectFolder:
    project = Project(ProjectId(uuid.uuid4()), "P", "", "", "", UnitSystem.METRIC)
    return ProjectFolder.create(tmp_path / "p.clarivo", project)


IMPLEMENTATIONS: dict[str, Callable[[Path], object]] = {
    "memory": lambda _: _Memory(),
    "sqlite": _folder,
}


@pytest.fixture(params=sorted(IMPLEMENTATIONS))
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[_Both]:
    made = IMPLEMENTATIONS[request.param](tmp_path)
    yield made  # type: ignore[misc]
    if isinstance(made, ProjectFolder):
        made.close()


def _session(started_at: datetime, room: RoomId = ROOM) -> MeasurementSession:
    return MeasurementSession(
        SessionId(uuid.uuid4()),
        room,
        started_at,
        "Hiển",
        RoomConditions(doors_open=False, hvac_on=True, occupants=3, notes="mưa to"),
    )


class TestSessions:
    def test_sessions_read_back_per_room_oldest_first(self, store: _Both) -> None:
        late = _session(datetime(2026, 12, 13, 10, tzinfo=UTC))
        early = _session(datetime(2026, 12, 13, 15, tzinfo=HANOI))  # 08:00 UTC
        store.add_session(late)
        store.add_session(early)
        store.add_session(_session(datetime(2026, 12, 13, tzinfo=UTC), RoomId(uuid.uuid4())))
        assert store.list_sessions(ROOM) == (early, late)

    def test_a_session_keeps_its_time_zone(self, store: _Both) -> None:
        session = _session(datetime(2026, 12, 13, 9, 30, tzinfo=HANOI))
        store.add_session(session)
        assert store.list_sessions(ROOM)[0].started_at.utcoffset() == timedelta(hours=7)

    def test_conditions_may_be_unknown(self, store: _Both) -> None:
        session = MeasurementSession(
            SessionId(uuid.uuid4()), ROOM, datetime(2026, 12, 13, tzinfo=UTC), ""
        )
        store.add_session(session)
        assert store.list_sessions(ROOM) == (session,)

    def test_the_same_session_cannot_be_added_twice(self, store: _Both) -> None:
        session = _session(datetime(2026, 12, 13, tzinfo=UTC))
        store.add_session(session)
        with pytest.raises(InvalidPortValueError):
            store.add_session(session)


class TestWorkflow:
    def test_a_room_starts_at_step_one(self, store: _Both) -> None:
        assert store.load_workflow(ROOM) == WorkflowState(ROOM, WorkflowStep.LAYOUT)

    def test_the_saved_step_comes_back(self, store: _Both) -> None:
        state = WorkflowState(ROOM, WorkflowStep.MEASURE_S, datetime(2026, 12, 13, 9, tzinfo=HANOI))
        store.save_workflow(state)
        assert store.load_workflow(ROOM) == state
        store.save_workflow(WorkflowState(ROOM, WorkflowStep.LINE_CHECK))
        assert store.load_workflow(ROOM).current_step is WorkflowStep.LINE_CHECK
        assert store.load_workflow(RoomId(uuid.uuid4())).current_step is WorkflowStep.LAYOUT


def test_conditions_check_the_count() -> None:
    with pytest.raises(InvalidPortValueError):
        RoomConditions(occupants=-1)
    with pytest.raises(InvalidPortValueError):
        RoomConditions(occupants=True)


def test_times_must_be_timezone_aware() -> None:
    with pytest.raises(InvalidPortValueError):
        _session(datetime(2026, 12, 13))
    with pytest.raises(InvalidPortValueError):
        WorkflowState(ROOM, connection_checked_at=datetime(2026, 12, 13))
