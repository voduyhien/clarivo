"""The Room and Project aggregates (overview §5, ADR-0014, ADR-0015).

A room holds its architecture, floor, furniture, seats, talkers, devices and channel map as
immutable tuples. Change it with :func:`dataclasses.replace` or the ``with_...`` methods; each
returns a new room. Rules that involve several objects are not raised here: they are reported by
:func:`clarivo.domain.validation.validate_room`.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Final, NewType
from uuid import UUID

from clarivo.domain.channels import ChannelMap, SpeakerZone
from clarivo.domain.devices import Lobe, MicArray, Speaker
from clarivo.domain.errors import InvalidGeometryError, InvalidLayoutError
from clarivo.domain.floor import FloorPlan
from clarivo.domain.furniture import Board, Lectern, Obstacle, Table, TableId
from clarivo.domain.people import MeasurementPoint, Seat, TalkerArea, TalkerPosition
from clarivo.domain.plan import Polygon2D, Pose2D
from clarivo.domain.seating import move_table
from clarivo.domain.units import Length, UnitSystem

RoomId = NewType("RoomId", UUID)
ProjectId = NewType("ProjectId", UUID)

# Defaults of a new room (both immutable, so one shared instance is safe).
FLAT_FLOOR: Final = FloorPlan()
NO_CHANNELS: Final = ChannelMap()


@dataclass(frozen=True, slots=True)
class DesignCounts:
    """Device counts from the design documents, to compare with the drawing.

    Attributes:
        speakers: Number of loudspeakers in the design; None if not given.
        mic_arrays: Number of MXA920 arrays in the design; None if not given.
    """

    speakers: int | None = None
    mic_arrays: int | None = None

    def __post_init__(self) -> None:
        for what, count in (("speakers", self.speakers), ("mic_arrays", self.mic_arrays)):
            if count is not None and count < 0:
                msg = f"design count {what} must not be negative, got {count}"
                raise InvalidLayoutError(msg)


@dataclass(frozen=True, slots=True)
class Room:
    """One room: architecture, furniture, people, devices and wiring.

    Attributes:
        id: Stable identifier.
        name: Name shown to the engineer.
        outline: Walls on the plan.
        ceiling_height: Ceiling height above the room's zero level.
        notes: Free notes (surfaces, finishes).
        floor: Raised or sloped floor regions.
        tables: Tables.
        boards: Boards, screens and displays.
        lecterns: Lecterns.
        obstacles: Columns, cabinets and other obstacles.
        seats: Seats.
        talker_areas: Areas where a talker moves.
        talker_positions: Explicit talker positions.
        speakers: Loudspeakers.
        zones: Speaker zones (each loudspeaker in exactly one, checked by validation).
        mic_arrays: MXA920 arrays with their lobes.
        measurement_points: Measurement microphone positions.
        channel_map: Lobe -> Tesira input.
        design_counts: Device counts from the design, if known.
    """

    id: RoomId
    name: str
    outline: Polygon2D
    ceiling_height: Length
    notes: str = ""
    floor: FloorPlan = FLAT_FLOOR
    tables: tuple[Table, ...] = ()
    boards: tuple[Board, ...] = ()
    lecterns: tuple[Lectern, ...] = ()
    obstacles: tuple[Obstacle, ...] = ()
    seats: tuple[Seat, ...] = ()
    talker_areas: tuple[TalkerArea, ...] = ()
    talker_positions: tuple[TalkerPosition, ...] = ()
    speakers: tuple[Speaker, ...] = ()
    zones: tuple[SpeakerZone, ...] = ()
    mic_arrays: tuple[MicArray, ...] = ()
    measurement_points: tuple[MeasurementPoint, ...] = ()
    channel_map: ChannelMap = NO_CHANNELS
    design_counts: DesignCounts | None = None

    def __post_init__(self) -> None:
        if self.ceiling_height.value_m <= 0.0:
            msg = f"ceiling height must be positive, got {self.ceiling_height.value_m!r} m"
            raise InvalidGeometryError(msg)

    @property
    def speaker_count(self) -> int:
        """Number of loudspeakers drawn (M)."""
        return len(self.speakers)

    @property
    def mic_array_count(self) -> int:
        """Number of MXA920 arrays drawn (N)."""
        return len(self.mic_arrays)

    @property
    def lobes(self) -> tuple[tuple[MicArray, Lobe], ...]:
        """Every lobe with the array it belongs to, in array order."""
        return tuple((array, lobe) for array in self.mic_arrays for lobe in array.lobes)

    def with_table_moved(self, table_id: TableId, new_pose: Pose2D) -> Room:
        """Return the room with a table moved; the seats attached to it follow.

        Raises:
            InvalidLayoutError: If the room has no table with that id.
        """
        table = next((t for t in self.tables if t.id == table_id), None)
        if table is None:
            msg = f"room {self.name!r} has no table {table_id}"
            raise InvalidLayoutError(msg)
        seats, moved = move_table(self.seats, table, new_pose)
        tables = tuple(moved if t.id == table_id else t for t in self.tables)
        return replace(self, tables=tables, seats=seats)


@dataclass(frozen=True, slots=True)
class Project:
    """A customer project with one or more rooms.

    Attributes:
        id: Stable identifier.
        name: Project name.
        client: Customer.
        site: Address or site name.
        engineer: Commissioning engineer.
        unit_system: Display units (storage is always metres, ADR-0004).
        rooms: Rooms; ids are unique.
    """

    id: ProjectId
    name: str
    client: str
    site: str
    engineer: str
    unit_system: UnitSystem = UnitSystem.METRIC
    rooms: tuple[Room, ...] = ()

    def __post_init__(self) -> None:
        if len({room.id for room in self.rooms}) != len(self.rooms):
            msg = f"project {self.name!r} lists the same room twice"
            raise InvalidLayoutError(msg)

    def with_room(self, room: Room) -> Project:
        """Return the project with ``room`` added.

        Raises:
            InvalidLayoutError: If a room with the same id is already there.
        """
        return replace(self, rooms=(*self.rooms, room))
