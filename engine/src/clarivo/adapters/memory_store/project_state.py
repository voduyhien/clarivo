"""Sessions and workflow states in memory, for the simulated bench and tests (task 3.2)."""

from __future__ import annotations

import threading

from clarivo.domain.room import RoomId
from clarivo.ports.errors import InvalidPortValueError
from clarivo.ports.measurement_store import SessionId
from clarivo.ports.project_state import MeasurementSession, WorkflowState


class InMemorySessionStore:
    """Measurement sessions in a dict."""

    def __init__(self) -> None:
        """Create an empty store."""
        self._lock = threading.Lock()
        self._sessions: dict[SessionId, MeasurementSession] = {}

    def add_session(self, session: MeasurementSession) -> None:
        """Store a session; an id already stored is refused."""
        with self._lock:
            if session.id in self._sessions:
                msg = f"session {session.id} is already stored"
                raise InvalidPortValueError(msg)
            self._sessions[session.id] = session

    def list_sessions(self, room_id: RoomId) -> tuple[MeasurementSession, ...]:
        """Sessions of a room, oldest first (ties in insertion order)."""
        with self._lock:
            found = [s for s in self._sessions.values() if s.room_id == room_id]
        return tuple(sorted(found, key=lambda s: s.started_at))


class InMemoryWorkflowStateStore:
    """Workflow states by room."""

    def __init__(self) -> None:
        """Create an empty store."""
        self._lock = threading.Lock()
        self._states: dict[RoomId, WorkflowState] = {}

    def load_workflow(self, room_id: RoomId) -> WorkflowState:
        """The stored state, or a fresh one at step ①."""
        with self._lock:
            return self._states.get(room_id, WorkflowState(room_id))

    def save_workflow(self, state: WorkflowState) -> None:
        """Store the state, replacing the earlier one."""
        with self._lock:
            self._states[state.room_id] = state
