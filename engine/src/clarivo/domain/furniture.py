"""Furniture on the plan: tables, boards, lecterns and obstacles (ADR-0014, ADR-0015).

Furniture is drawn in 2D. A table stores its shape in local coordinates plus a rigid
:class:`~clarivo.domain.plan.Pose2D`, so moving or rotating it is one pose change and the seats
attached to it can follow (see :func:`clarivo.domain.seating.move_table`).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Final, NewType
from uuid import UUID

from clarivo.domain.errors import InvalidGeometryError
from clarivo.domain.geometry import Angle
from clarivo.domain.heights import TABLE_TOP_HEIGHT
from clarivo.domain.plan import GEOMETRY_TOLERANCE_M, Point2D, Polygon2D, Pose2D
from clarivo.domain.units import Length

TableId = NewType("TableId", UUID)
BoardId = NewType("BoardId", UUID)
LecternId = NewType("LecternId", UUID)
ObstacleId = NewType("ObstacleId", UUID)

# Footprint of a typical lectern; only used for drawing and the seat-overlap warning.
LECTERN_WIDTH: Final = Length.from_m(0.6)
LECTERN_DEPTH: Final = Length.from_m(0.45)


class TableShape(Enum):
    """Shape of a table top."""

    RECTANGLE = "rectangle"  # CHỮ NHẬT
    SQUARE = "square"  # VUÔNG
    ROUND = "round"  # TRÒN
    OVAL = "oval"  # OVAL
    U_SHAPE = "u_shape"  # CHỮ U, open towards local +y
    POLYGON = "polygon"  # ĐA GIÁC, any outline


def _require_positive(length: Length, what: str) -> None:
    if length.value_m <= 0.0:
        msg = f"{what} must be positive, got {length.value_m!r} m"
        raise InvalidGeometryError(msg)


def _u_outline(width: Length, depth: Length, arm_width: Length) -> Polygon2D:
    """Return a U open towards +y, centred on the origin, base along y = -depth / 2."""
    w = width.value_m / 2
    d = depth.value_m / 2
    a = arm_width.value_m
    if 2 * a >= width.value_m or a >= depth.value_m:
        msg = f"U-table arms {a} m wide leave no opening in {width.value_m} x {depth.value_m} m"
        raise InvalidGeometryError(msg)
    return Polygon2D(
        (
            Point2D.from_m(-w, -d),
            Point2D.from_m(w, -d),
            Point2D.from_m(w, d),
            Point2D.from_m(w - a, d),
            Point2D.from_m(w - a, -d + a),
            Point2D.from_m(-w + a, -d + a),
            Point2D.from_m(-w + a, d),
            Point2D.from_m(-w, d),
        )
    )


@dataclass(frozen=True, slots=True)
class Table:
    """A table. Use the class-method factories rather than the constructor.

    Attributes:
        id: Stable identifier.
        name: Name shown to the engineer.
        shape: Shape of the top.
        pose: Placement of the local origin (the table centre) on the plan.
        width: Size along local x (diameter for a round table).
        depth: Size along local y.
        arm_width: Width of the arms and base of a U table; None otherwise.
        custom_outline: Local outline of a POLYGON table; None otherwise.
        top_height: Height of the top above the local floor.
    """

    id: TableId
    name: str
    shape: TableShape
    pose: Pose2D
    width: Length
    depth: Length
    arm_width: Length | None = None
    custom_outline: Polygon2D | None = None
    top_height: Length = TABLE_TOP_HEIGHT

    def __post_init__(self) -> None:
        self.local_outline()  # raises if the dimensions do not make a valid outline

    @classmethod
    def rectangle(
        cls,
        width: Length,
        depth: Length,
        pose: Pose2D,
        *,
        name: str = "",
        new_id: Callable[[], UUID] = uuid.uuid4,
    ) -> Table:
        """Return a rectangular table, ``width`` along local x."""
        return cls(TableId(new_id()), name, TableShape.RECTANGLE, pose, width, depth)

    @classmethod
    def square(
        cls, side: Length, pose: Pose2D, *, name: str = "", new_id: Callable[[], UUID] = uuid.uuid4
    ) -> Table:
        """Return a square table."""
        return cls(TableId(new_id()), name, TableShape.SQUARE, pose, side, side)

    @classmethod
    def round(
        cls,
        diameter: Length,
        pose: Pose2D,
        *,
        name: str = "",
        new_id: Callable[[], UUID] = uuid.uuid4,
    ) -> Table:
        """Return a round table."""
        return cls(TableId(new_id()), name, TableShape.ROUND, pose, diameter, diameter)

    @classmethod
    def oval(
        cls,
        width: Length,
        depth: Length,
        pose: Pose2D,
        *,
        name: str = "",
        new_id: Callable[[], UUID] = uuid.uuid4,
    ) -> Table:
        """Return an elliptical table with axes ``width`` (local x) and ``depth`` (local y)."""
        return cls(TableId(new_id()), name, TableShape.OVAL, pose, width, depth)

    @classmethod
    def u_shape(
        cls,
        width: Length,
        depth: Length,
        arm_width: Length,
        pose: Pose2D,
        *,
        name: str = "",
        new_id: Callable[[], UUID] = uuid.uuid4,
    ) -> Table:
        """Return a U table: outer ``width`` x ``depth``, open towards local +y.

        Raises:
            InvalidGeometryError: If the arms leave no opening.
        """
        return cls(
            TableId(new_id()), name, TableShape.U_SHAPE, pose, width, depth, arm_width=arm_width
        )

    @classmethod
    def polygon(
        cls,
        outline: Polygon2D,
        pose: Pose2D,
        *,
        name: str = "",
        new_id: Callable[[], UUID] = uuid.uuid4,
    ) -> Table:
        """Return a table with any outline, given in local coordinates."""
        xs = [v.x.value_m for v in outline.vertices]
        ys = [v.y.value_m for v in outline.vertices]
        return cls(
            TableId(new_id()),
            name,
            TableShape.POLYGON,
            pose,
            Length.from_m(max(xs) - min(xs)),
            Length.from_m(max(ys) - min(ys)),
            custom_outline=outline,
        )

    def local_outline(self) -> Polygon2D:
        """Return the outline in table coordinates (centre at the origin for built-in shapes).

        Raises:
            InvalidGeometryError: If the dimensions do not make a valid outline.
        """
        _require_positive(self.width, "width")
        _require_positive(self.depth, "depth")
        match self.shape:
            case TableShape.RECTANGLE | TableShape.SQUARE:
                return Polygon2D.rectangle(self.width, self.depth)
            case TableShape.ROUND | TableShape.OVAL:
                half_w = Length.from_m(self.width.value_m / 2)
                half_d = Length.from_m(self.depth.value_m / 2)
                return Polygon2D.ellipse(half_w, half_d)
            case TableShape.U_SHAPE:
                if self.arm_width is None:
                    msg = "a U table needs arm_width"
                    raise InvalidGeometryError(msg)
                _require_positive(self.arm_width, "arm_width")
                return _u_outline(self.width, self.depth, self.arm_width)
            case TableShape.POLYGON:
                if self.custom_outline is None:
                    msg = "a polygon table needs custom_outline"
                    raise InvalidGeometryError(msg)
                return self.custom_outline

    def footprint(self) -> Polygon2D:
        """Return the outline on the plan."""
        return self.local_outline().transformed(self.pose)

    def with_pose(self, pose: Pose2D) -> Table:
        """Return the same table placed at ``pose``."""
        return Table(
            self.id,
            self.name,
            self.shape,
            pose,
            self.width,
            self.depth,
            self.arm_width,
            self.custom_outline,
            self.top_height,
        )


@dataclass(frozen=True, slots=True)
class Board:
    """A whiteboard, screen or display on a wall: a segment with the direction it faces.

    Attributes:
        id: Stable identifier.
        name: Name shown to the engineer.
        start: One end on the plan.
        end: The other end.
        facing: Direction the board faces, into the room (a talker in front faces the same way).
    """

    id: BoardId
    name: str
    start: Point2D
    end: Point2D
    facing: Angle

    def __post_init__(self) -> None:
        if self.start.distance_to(self.end).value_m <= GEOMETRY_TOLERANCE_M:
            msg = f"board {self.name!r} has no length"
            raise InvalidGeometryError(msg)


@dataclass(frozen=True, slots=True)
class Lectern:
    """A lectern; the talker stands behind it, facing :attr:`facing`.

    Attributes:
        id: Stable identifier.
        name: Name shown to the engineer.
        pose: Centre and orientation; local +x is the direction the talker faces.
        width: Size across the talker.
        depth: Size along the facing direction.
    """

    id: LecternId
    name: str
    pose: Pose2D
    width: Length = LECTERN_WIDTH
    depth: Length = LECTERN_DEPTH

    @property
    def facing(self) -> Angle:
        """Direction the talker at the lectern faces."""
        return self.pose.rotation

    def footprint(self) -> Polygon2D:
        """Return the outline on the plan."""
        return Polygon2D.rectangle(self.depth, self.width).transformed(self.pose)


@dataclass(frozen=True, slots=True)
class Obstacle:
    """Anything on the floor that is not furniture with seats: a column, a cabinet, a rack.

    Attributes:
        id: Stable identifier.
        name: Name shown to the engineer.
        outline: Outline on the plan.
    """

    id: ObstacleId
    name: str
    outline: Polygon2D
