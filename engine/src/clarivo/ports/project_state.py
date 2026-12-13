"""Measurement sessions and the workflow position of each room (overview §5 and §6, task 3.2).

Two small ports beside ``ProjectRepository`` and ``MeasurementStore``; the project folder
implements all of them (ADR-0008).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Protocol

from clarivo.domain.room import RoomId
from clarivo.ports.errors import InvalidPortValueError
from clarivo.ports.measurement_store import SessionId


class WorkflowStep(Enum):
    """The nine steps of the commissioning wizard (overview §6), in order."""

    LAYOUT = 1  # ① Mặt bằng
    CONNECT = 2  # ② Kết nối
    LINE_CHECK = 3  # ③ Line check
    MEASURE_H = 4  # ④ Đo H
    MEASURE_S = 5  # ⑤ Đo tại ghế S
    MEASURE_TALKERS = 6  # ⑥ Đo người nói D, M
    DESIGN = 7  # ⑦ Thiết kế
    APPLY_VERIFY = 8  # ⑧ Áp và kiểm chứng
    REPORT = 9  # ⑨ Báo cáo


@dataclass(frozen=True, slots=True)
class RoomConditions:
    """The state of the room during a session (decision P4, proposed).

    Attributes:
        doors_open: Doors open; None if not noted.
        hvac_on: Air conditioning or ventilation running; None if not noted.
        occupants: People in the room; None if not noted.
        notes: Anything else.
    """

    doors_open: bool | None = None
    hvac_on: bool | None = None
    occupants: int | None = None
    notes: str = ""

    def __post_init__(self) -> None:
        if self.occupants is not None and (isinstance(self.occupants, bool) or self.occupants < 0):
            msg = f"occupants must be a count >= 0, got {self.occupants!r}"
            raise InvalidPortValueError(msg)


@dataclass(frozen=True, slots=True)
class MeasurementSession:
    """One visit to measure a room: when, by whom, in which conditions (overview §5).

    Attributes:
        id: Identity, named by the records taken in it.
        room_id: Room measured.
        started_at: Start, timezone-aware.
        engineer: Who measured.
        conditions: State of the room.
    """

    id: SessionId
    room_id: RoomId
    started_at: datetime
    engineer: str
    conditions: RoomConditions = RoomConditions()

    def __post_init__(self) -> None:
        if self.started_at.tzinfo is None:
            msg = "started_at must be timezone-aware"
            raise InvalidPortValueError(msg)


@dataclass(frozen=True, slots=True)
class WorkflowState:
    """Where the engineer is in the wizard for one room; reopening a project returns here.

    Attributes:
        room_id: The room.
        current_step: The step shown.
        connection_checked_at: When step ② last confirmed the devices (task 3.5); None if not.
    """

    room_id: RoomId
    current_step: WorkflowStep = WorkflowStep.LAYOUT
    connection_checked_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.connection_checked_at is not None and self.connection_checked_at.tzinfo is None:
            msg = "connection_checked_at must be timezone-aware"
            raise InvalidPortValueError(msg)


class SessionStore(Protocol):
    """Stores measurement sessions."""

    def add_session(self, session: MeasurementSession) -> None:
        """Store a session.

        Raises:
            InvalidPortValueError: If a session with the same id is already stored.
        """
        ...

    def list_sessions(self, room_id: RoomId) -> tuple[MeasurementSession, ...]:
        """Sessions of a room, oldest first."""
        ...


class WorkflowStateStore(Protocol):
    """Keeps each room's place in the wizard."""

    def load_workflow(self, room_id: RoomId) -> WorkflowState:
        """The stored state, or a fresh one at step ① if none was saved."""
        ...

    def save_workflow(self, state: WorkflowState) -> None:
        """Store the state of its room, replacing the earlier one."""
        ...
