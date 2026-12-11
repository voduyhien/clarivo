"""Seats, talkers and measurement points (ADR-0014, ADR-0015; decisions B14, B15).

All of them are drawn on the plan and store their height **above the local floor**; their
absolute height comes from the room's :class:`~clarivo.domain.floor.FloorPlan`.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Final, NewType
from uuid import UUID

from clarivo.domain.errors import InvalidLayoutError
from clarivo.domain.floor import FloorPlan
from clarivo.domain.furniture import Board, TableId
from clarivo.domain.geometry import Angle, Point3D
from clarivo.domain.heights import (
    MEASUREMENT_MIC_HEIGHT,
    SEATED_EAR_HEIGHT,
    SEATED_MOUTH_HEIGHT,
    STANDING_MOUTH_HEIGHT,
    require_above_floor,
)
from clarivo.domain.plan import Point2D, Polygon2D, Pose2D
from clarivo.domain.units import Length

SeatId = NewType("SeatId", UUID)
TalkerPositionId = NewType("TalkerPositionId", UUID)
TalkerAreaId = NewType("TalkerAreaId", UUID)
MeasurementPointId = NewType("MeasurementPointId", UUID)

# Radius of a seat with a seated person, for the seat/furniture overlap warning (~0.5 m across).
SEAT_FOOTPRINT_RADIUS: Final = Length.from_m(0.25)
# A talker area is represented by 1..9 measured talker positions (task 0.4); 3 by default.
MIN_REPRESENTATIVE_POSITIONS: Final = 1
MAX_REPRESENTATIVE_POSITIONS: Final = 9
DEFAULT_REPRESENTATIVE_POSITIONS: Final = 3
# The talker reference R is measured this far in front of the talker simulator, on its axis
# (ADR-0010, glossary ``talker_reference_1m``).
TALKER_REFERENCE_DISTANCE: Final = Length.from_m(1.0)


def _on_floor(floor: FloorPlan, position: Point2D, height_above_floor: Length) -> Point3D:
    return Point3D(position.x, position.y, floor.floor_height_at(position) + height_above_floor)


class SeatRole(Enum):
    """What happens at a seat."""

    LISTEN = "listen"  # NGHE
    SPEAK_AND_LISTEN = "speak_and_listen"  # NÓI VÀ NGHE: also a talker position for its lobe


class VocalEffort(Enum):
    """Talker vocal effort and its A-weighted level at 1 m on axis.

    TO VERIFY against IEC 60268-16:2020 (review B15). NORMAL = 60 dBA at 1 m is the reference
    voice level used for EAD and STI (ADR-0012); the others are 6 dB steps.
    """

    RELAXED = 54.0  # NHỎ
    NORMAL = 60.0  # BÌNH THƯỜNG
    RAISED = 66.0  # TO
    LOUD = 72.0  # RẤT TO

    @property
    def level_dba_at_1m(self) -> float:
        """A-weighted speech level at 1 m in front of the mouth, in dBA."""
        return float(self.value)


@dataclass(frozen=True, slots=True)
class Seat:
    """A listener's seat; a SPEAK_AND_LISTEN seat is also a talker position.

    Attributes:
        id: Stable identifier.
        name: Name shown to the engineer; unique in a room.
        position: Seat centre on the plan.
        facing: Direction the seated person faces.
        role: Listen only, or speak and listen.
        ear_height_above_floor: Ear height above the local floor.
        mouth_height_above_floor: Mouth height above the local floor.
        table_id: Table the seat belongs to, if any (it moves with the table).
    """

    id: SeatId
    name: str
    position: Point2D
    facing: Angle
    role: SeatRole = SeatRole.LISTEN
    ear_height_above_floor: Length = SEATED_EAR_HEIGHT
    mouth_height_above_floor: Length = SEATED_MOUTH_HEIGHT
    table_id: TableId | None = None

    def __post_init__(self) -> None:
        require_above_floor(self.ear_height_above_floor, "ear_height_above_floor")
        require_above_floor(self.mouth_height_above_floor, "mouth_height_above_floor")

    def ear_point(self, floor: FloorPlan) -> Point3D:
        """Return the absolute ear position."""
        return _on_floor(floor, self.position, self.ear_height_above_floor)

    def mouth_point(self, floor: FloorPlan) -> Point3D:
        """Return the absolute mouth position."""
        return _on_floor(floor, self.position, self.mouth_height_above_floor)

    def moved(self, pose: Pose2D) -> Seat:
        """Return the seat moved by a rigid pose (position and facing)."""
        return Seat(
            self.id,
            self.name,
            pose.apply(self.position),
            self.facing + pose.rotation,
            self.role,
            self.ear_height_above_floor,
            self.mouth_height_above_floor,
            self.table_id,
        )


@dataclass(frozen=True, slots=True)
class TalkerPosition:
    """A point where a talker (or the talker simulator) stands or sits.

    Attributes:
        id: Stable identifier.
        position: Mouth position on the plan.
        facing: Direction the talker faces.
        mouth_height_above_floor: Mouth height above the local floor (standing by default).
        vocal_effort: Vocal effort used for prediction (NORMAL by default).
        name: Name shown to the engineer.
    """

    id: TalkerPositionId
    position: Point2D
    facing: Angle
    mouth_height_above_floor: Length = STANDING_MOUTH_HEIGHT
    vocal_effort: VocalEffort = VocalEffort.NORMAL
    name: str = ""

    def __post_init__(self) -> None:
        require_above_floor(self.mouth_height_above_floor, "mouth_height_above_floor")

    def mouth_point(self, floor: FloorPlan) -> Point3D:
        """Return the absolute mouth position."""
        return _on_floor(floor, self.position, self.mouth_height_above_floor)

    def reference_point(self, floor: FloorPlan) -> Point3D:
        """Where the M23 measures the talker reference R: 1 m ahead, at mouth height (ADR-0010).

        The axis is horizontal, along ``facing``.
        """
        mouth = self.mouth_point(floor)
        distance_m = TALKER_REFERENCE_DISTANCE.value_m
        return Point3D(
            Length.from_m(mouth.x.value_m + distance_m * math.cos(self.facing.rad)),
            Length.from_m(mouth.y.value_m + distance_m * math.sin(self.facing.rad)),
            mouth.z,
        )


def _interior_point(outline: Polygon2D) -> Point2D:
    """Return the centroid if it is inside, else the middle of the widest span through it.

    The horizontal line through the centroid crosses the outline an even number of times (edges
    are taken half-open, so a vertex on the line counts once); the middle of the widest inside
    span is inside even for concave outlines.
    """
    centroid = outline.centroid
    if outline.contains(centroid):
        return centroid
    y_m = centroid.y.value_m
    crossings: list[float] = []
    for a, b in outline.edges:
        ay_m, by_m = a.y.value_m, b.y.value_m
        if (ay_m > y_m) != (by_m > y_m):
            crossings.append(
                a.x.value_m + (y_m - ay_m) * (b.x.value_m - a.x.value_m) / (by_m - ay_m)
            )
    crossings.sort()
    spans = list(zip(crossings[0::2], crossings[1::2], strict=True))
    left_m, right_m = max(spans, key=lambda span: span[1] - span[0])
    return Point2D.from_m((left_m + right_m) / 2, y_m)


@dataclass(frozen=True, slots=True)
class TalkerArea:
    """An area where a talker moves, e.g. the strip in front of a board (ADR-0015).

    Attributes:
        id: Stable identifier.
        name: Name shown to the engineer.
        outline: Area outline on the plan.
        mouth_height_above_floor: Mouth height above the local floor (standing by default).
        facing: Direction talkers face; None to face away from a linked board.
    """

    id: TalkerAreaId
    name: str
    outline: Polygon2D
    mouth_height_above_floor: Length = STANDING_MOUTH_HEIGHT
    facing: Angle | None = None

    def __post_init__(self) -> None:
        require_above_floor(self.mouth_height_above_floor, "mouth_height_above_floor")

    def representative_positions(
        self,
        count: int = DEFAULT_REPRESENTATIVE_POSITIONS,
        *,
        board: Board | None = None,
        new_id: Callable[[], UUID] = uuid.uuid4,
    ) -> tuple[TalkerPosition, ...]:
        """Return ``count`` talker positions that spread over the area.

        The first is the centroid (or an inside point for a concave outline). Each next one is
        the vertex or edge midpoint farthest from all positions already chosen (greedy
        farthest-point sampling, Gonzalez 1985); ties go to the earlier candidate.

        Args:
            count: Number of positions, 1..9.
            board: Board the talker stands in front of; gives the facing if :attr:`facing` is
                None.
            new_id: Source of ids for the positions.

        Raises:
            InvalidLayoutError: If ``count`` is out of range or larger than the candidates, or if
                there is neither a facing nor a board.
        """
        if not MIN_REPRESENTATIVE_POSITIONS <= count <= MAX_REPRESENTATIVE_POSITIONS:
            msg = (
                f"count must be in {MIN_REPRESENTATIVE_POSITIONS}..{MAX_REPRESENTATIVE_POSITIONS}"
                f", got {count}"
            )
            raise InvalidLayoutError(msg)
        facing = self.facing if self.facing is not None else board.facing if board else None
        if facing is None:
            msg = f"talker area {self.name!r} needs a facing or a board"
            raise InvalidLayoutError(msg)
        candidates = [
            *self.outline.vertices,
            *(
                Point2D.from_m((a.x.value_m + b.x.value_m) / 2, (a.y.value_m + b.y.value_m) / 2)
                for a, b in self.outline.edges
            ),
        ]
        if count - 1 > len(candidates):
            msg = f"talker area {self.name!r} offers only {len(candidates) + 1} positions"
            raise InvalidLayoutError(msg)
        chosen = [_interior_point(self.outline)]
        nearest_m = [c.distance_to(chosen[0]).value_m for c in candidates]
        while len(chosen) < count:
            best = max(range(len(candidates)), key=lambda i: (nearest_m[i], -i))
            pick = candidates[best]
            chosen.append(pick)
            nearest_m = [
                min(d, c.distance_to(pick).value_m)
                for d, c in zip(nearest_m, candidates, strict=True)
            ]
        return tuple(
            TalkerPosition(
                TalkerPositionId(new_id()),
                point,
                facing,
                self.mouth_height_above_floor,
                name=f"{self.name} {k + 1}",
            )
            for k, point in enumerate(chosen)
        )


@dataclass(frozen=True, slots=True)
class MeasurementPoint:
    """Where the Earthworks M23 is placed for a measurement (ADR-0002).

    Attributes:
        id: Stable identifier.
        name: Name shown to the engineer.
        position: Microphone position on the plan.
        mic_height_above_floor: Capsule height above the local floor (seated ear by default).
    """

    id: MeasurementPointId
    name: str
    position: Point2D
    mic_height_above_floor: Length = MEASUREMENT_MIC_HEIGHT

    def __post_init__(self) -> None:
        require_above_floor(self.mic_height_above_floor, "mic_height_above_floor")

    def mic_point(self, floor: FloorPlan) -> Point3D:
        """Return the absolute capsule position."""
        return _on_floor(floor, self.position, self.mic_height_above_floor)


def facing_towards(source: Point2D, target: Point2D) -> Angle:
    """Return the plan angle from ``source`` towards ``target``."""
    return Angle.from_rad(
        math.atan2(target.y.value_m - source.y.value_m, target.x.value_m - source.x.value_m)
    )
