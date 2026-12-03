"""Pure factories that lay out seats: around a table, in straight rows, in arcs.

Each factory returns new value objects; nothing is stored or mutated. Ids come from ``new_id``
(``uuid4`` by default) so tests can pass a deterministic source.
"""

from __future__ import annotations

import itertools
import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final
from uuid import UUID

from clarivo.domain.errors import InvalidLayoutError
from clarivo.domain.floor import FlatFloorRegion, FloorRegionId
from clarivo.domain.furniture import Table, TableShape
from clarivo.domain.geometry import Angle
from clarivo.domain.people import Seat, SeatId, SeatRole
from clarivo.domain.plan import Point2D, Polygon2D, Pose2D
from clarivo.domain.units import Length

# Seat centre to table edge: chair pulled in to a table (task 0.4 defaults, approved by Hiển).
SEAT_OFFSET_FROM_TABLE_EDGE: Final = Length.from_m(0.40)
# Seat-to-seat distance along a table edge.
SEAT_SPACING_AROUND_TABLE: Final = Length.from_m(0.65)
# Auditorium seat pitch within a row and row-to-row distance.
ROW_SEAT_PITCH: Final = Length.from_m(0.55)
ROW_SPACING: Final = Length.from_m(0.95)
# Samples of a round/oval table edge for equal arc-length seat spacing; 0.5 deg per step.
CURVE_SAMPLES: Final = 720
# Sides of a polygon approximating one arc of a tiered row (as for round tables).
ARC_SEGMENTS: Final = 32
# Guard against floor(n) losing a seat when the edge is an exact multiple of the spacing.
_COUNT_EPSILON: Final = 1e-9
# Seats on the outside of a U table: base (edge 0), right arm (edge 1), left arm (edge 7).
_U_OUTER_EDGES: Final = (0, 1, 7)
_LETTERS: Final = 26
# Default rise and base height of a row block: flat floor at the room's zero level.
NO_RISE: Final = Length.zero()


@dataclass(frozen=True, slots=True)
class SeatingBlock:
    """Seats of a row block and, for tiered rows, one flat floor region (step) per row.

    Attributes:
        seats: Seats, row by row, left to right as seen from the seats.
        floor_regions: One step per row when the rows rise; empty otherwise.
    """

    seats: tuple[Seat, ...]
    floor_regions: tuple[FlatFloorRegion, ...]


def _require_positive(length: Length, what: str) -> None:
    if length.value_m <= 0.0:
        msg = f"{what} must be positive, got {length.value_m!r} m"
        raise InvalidLayoutError(msg)


def _require_count(count: int, what: str) -> None:
    if count < 1:
        msg = f"{what} must be >= 1, got {count}"
        raise InvalidLayoutError(msg)


def _count_for(length_m: float, spacing: Length) -> int:
    return math.floor(length_m / spacing.value_m + _COUNT_EPSILON)


def _resolve_counts(
    lengths_m: list[float], per_side: tuple[int, ...] | None, spacing: Length
) -> list[int]:
    if per_side is None:
        return [_count_for(length_m, spacing) for length_m in lengths_m]
    if len(per_side) != len(lengths_m):
        msg = f"this table takes {len(lengths_m)} seat counts, got {len(per_side)}"
        raise InvalidLayoutError(msg)
    if any(count < 0 for count in per_side):
        msg = f"seat counts must not be negative, got {per_side}"
        raise InvalidLayoutError(msg)
    return list(per_side)


def _edge_seats(
    outline: Polygon2D, edge_indices: tuple[int, ...], counts: list[int]
) -> list[tuple[Point2D, Angle]]:
    """Return local (position, facing) pairs on the given edges, centred in equal segments."""
    offset_m = SEAT_OFFSET_FROM_TABLE_EDGE.value_m
    placed: list[tuple[Point2D, Angle]] = []
    for index, count in zip(edge_indices, counts, strict=True):
        a, b = outline.edges[index]
        normal = outline.outward_normal(index)
        inward = Angle.from_rad(math.atan2(-normal.y, -normal.x))
        for k in range(count):
            t = (k + 0.5) / count
            x_m = a.x.value_m + t * (b.x.value_m - a.x.value_m) + offset_m * normal.x
            y_m = a.y.value_m + t * (b.y.value_m - a.y.value_m) + offset_m * normal.y
            placed.append((Point2D.from_m(x_m, y_m), inward))
    return placed


def _ellipse_point_and_normal(
    semi_x_m: float, semi_y_m: float, theta_rad: float
) -> tuple[float, float, float, float]:
    cos_t, sin_t = math.cos(theta_rad), math.sin(theta_rad)
    nx, ny = cos_t / semi_x_m, sin_t / semi_y_m
    norm = math.hypot(nx, ny)
    return semi_x_m * cos_t, semi_y_m * sin_t, nx / norm, ny / norm


def _curve_seats(
    table: Table, per_side: tuple[int, ...] | None, spacing: Length
) -> list[tuple[Point2D, Angle]]:
    """Return local seats spread at equal arc length along a round or oval table edge."""
    semi_x_m = table.width.value_m / 2
    semi_y_m = table.depth.value_m / 2
    thetas = [2 * math.pi * k / CURVE_SAMPLES for k in range(CURVE_SAMPLES + 1)]
    edge = [_ellipse_point_and_normal(semi_x_m, semi_y_m, t)[:2] for t in thetas]
    cumulative_m = [0.0]
    for (x0, y0), (x1, y1) in itertools.pairwise(edge):
        cumulative_m.append(cumulative_m[-1] + math.hypot(x1 - x0, y1 - y0))
    perimeter_m = cumulative_m[-1]
    (count,) = _resolve_counts([perimeter_m], per_side, spacing)
    offset_m = SEAT_OFFSET_FROM_TABLE_EDGE.value_m
    placed: list[tuple[Point2D, Angle]] = []
    segment = 0
    for k in range(count):
        target_m = perimeter_m * k / count
        while cumulative_m[segment + 1] < target_m:
            segment += 1
        span_m = cumulative_m[segment + 1] - cumulative_m[segment]
        fraction = (target_m - cumulative_m[segment]) / span_m
        theta = thetas[segment] + fraction * (thetas[segment + 1] - thetas[segment])
        x_m, y_m, nx, ny = _ellipse_point_and_normal(semi_x_m, semi_y_m, theta)
        position = Point2D.from_m(x_m + offset_m * nx, y_m + offset_m * ny)
        placed.append((position, Angle.from_rad(math.atan2(-ny, -nx))))
    return placed


def seats_around_table(
    table: Table,
    *,
    per_side: tuple[int, ...] | None = None,
    spacing: Length = SEAT_SPACING_AROUND_TABLE,
    role: SeatRole = SeatRole.SPEAK_AND_LISTEN,
    name_prefix: str = "",
    new_id: Callable[[], UUID] = uuid.uuid4,
) -> tuple[Seat, ...]:
    """Return seats around ``table``, each facing the table, attached to it by ``table_id``.

    Seat centres are :data:`SEAT_OFFSET_FROM_TABLE_EDGE` outside the edge. Polygonal tables get
    seats on every edge, in edge order, each centred in an equal share of the edge. A U table gets
    seats on its outside only (base, right arm, left arm). Round and oval tables get seats at equal
    arc length along the edge, starting on local +x and going counter-clockwise.

    Args:
        table: The table.
        per_side: Seats per seat side (one count for round/oval, three for U, one per edge
            otherwise). None to derive each count as ``floor(edge length / spacing)``.
        spacing: Seat spacing along the table edge, used when ``per_side`` is None.
        role: Role of every seat (talkers at a meeting table by default).
        name_prefix: Seat names are ``name_prefix`` followed by 1, 2, 3...
        new_id: Source of seat ids.

    Raises:
        InvalidLayoutError: If ``per_side`` has the wrong length or a negative count, or the
            spacing is not positive.
    """
    _require_positive(spacing, "spacing")
    if table.shape in {TableShape.ROUND, TableShape.OVAL}:
        local = _curve_seats(table, per_side, spacing)
    else:
        outline = table.local_outline()
        edge_indices = (
            _U_OUTER_EDGES
            if table.shape is TableShape.U_SHAPE
            else tuple(range(len(outline.vertices)))
        )
        lengths_m = [
            outline.edges[i][0].distance_to(outline.edges[i][1]).value_m for i in edge_indices
        ]
        local = _edge_seats(outline, edge_indices, _resolve_counts(lengths_m, per_side, spacing))
    return tuple(
        Seat(
            SeatId(new_id()),
            f"{name_prefix}{k + 1}",
            table.pose.apply(position),
            facing + table.pose.rotation,
            role,
            table_id=table.id,
        )
        for k, (position, facing) in enumerate(local)
    )


def move_table(
    seats: tuple[Seat, ...], table: Table, new_pose: Pose2D
) -> tuple[tuple[Seat, ...], Table]:
    """Move ``table`` to ``new_pose``; its seats follow by the same rigid motion.

    Seats of other tables and loose seats are returned unchanged, in the same order.

    Returns:
        The updated seats and the moved table.
    """
    motion = new_pose.compose(table.pose.inverse())
    moved = tuple(seat.moved(motion) if seat.table_id == table.id else seat for seat in seats)
    return moved, table.with_pose(new_pose)


def _row_label(row: int) -> str:
    """Return A, B, ..., Z, AA, AB, ... for row 0, 1, 2, ..."""
    label = ""
    number = row + 1
    while number:
        number, remainder = divmod(number - 1, _LETTERS)
        label = chr(ord("A") + remainder) + label
    return label


@dataclass(frozen=True, slots=True)
class _RowOptions:
    rows: int
    seats_per_row: int
    seat_pitch: Length
    row_spacing: Length
    rise_per_row: Length
    base_height: Length

    def check(self) -> None:
        _require_count(self.rows, "rows")
        _require_count(self.seats_per_row, "seats_per_row")
        _require_positive(self.seat_pitch, "seat_pitch")
        _require_positive(self.row_spacing, "row_spacing")
        if self.rise_per_row.value_m < 0.0:
            msg = f"rise_per_row must not be negative, got {self.rise_per_row.value_m!r} m"
            raise InvalidLayoutError(msg)

    def step_height(self, row: int) -> Length:
        return Length.from_m(self.base_height.value_m + row * self.rise_per_row.value_m)

    @property
    def tiered(self) -> bool:
        return self.rise_per_row.value_m > 0.0


def _steps(
    outlines: list[Polygon2D], options: _RowOptions, new_id: Callable[[], UUID]
) -> tuple[FlatFloorRegion, ...]:
    if not options.tiered:
        return ()
    return tuple(
        FlatFloorRegion(
            FloorRegionId(new_id()), f"Row {_row_label(row)}", outline, options.step_height(row)
        )
        for row, outline in enumerate(outlines)
    )


def seat_rows_straight(
    origin: Pose2D,
    *,
    rows: int,
    seats_per_row: int,
    seat_pitch: Length = ROW_SEAT_PITCH,
    row_spacing: Length = ROW_SPACING,
    rise_per_row: Length = NO_RISE,
    base_height: Length = NO_RISE,
    role: SeatRole = SeatRole.LISTEN,
    name_prefix: str = "",
    new_id: Callable[[], UUID] = uuid.uuid4,
) -> SeatingBlock:
    """Return a block of straight rows; seats face local +y (the front).

    The first row (A) is centred on the origin of ``origin``; further rows are ``row_spacing``
    behind it (local -y). Seat names are ``name_prefix`` + row letter + number, e.g. ``A1``.
    If ``rise_per_row > 0``, each row stands on its own flat step at
    ``base_height + row * rise_per_row``; seat heights stay relative to that step (ADR-0014).

    Raises:
        InvalidLayoutError: If a count is < 1, a spacing is not positive or the rise is negative.
    """
    options = _RowOptions(rows, seats_per_row, seat_pitch, row_spacing, rise_per_row, base_height)
    options.check()
    pitch_m, spacing_m = seat_pitch.value_m, row_spacing.value_m
    half_width_m = seats_per_row * pitch_m / 2
    facing = Angle.from_deg(90.0) + origin.rotation
    seats: list[Seat] = []
    outlines: list[Polygon2D] = []
    for row in range(rows):
        label = _row_label(row)
        y_m = -row * spacing_m
        for k in range(seats_per_row):
            x_m = (k - (seats_per_row - 1) / 2) * pitch_m
            seats.append(
                Seat(
                    SeatId(new_id()),
                    f"{name_prefix}{label}{k + 1}",
                    origin.apply(Point2D.from_m(x_m, y_m)),
                    facing,
                    role,
                )
            )
        front_m, back_m = (-row + 0.5) * spacing_m, (-row - 0.5) * spacing_m
        corners = (
            (-half_width_m, back_m),
            (half_width_m, back_m),
            (half_width_m, front_m),
            (-half_width_m, front_m),
        )
        outlines.append(Polygon2D(tuple(origin.apply(Point2D.from_m(x, y)) for x, y in corners)))
    return SeatingBlock(tuple(seats), _steps(outlines, options, new_id))


def _arc_outline(
    centre: Point2D, inner_m: float, outer_m: float, angles_rad: list[float]
) -> Polygon2D:
    def at(radius_m: float, angle_rad: float) -> Point2D:
        return Point2D.from_m(
            centre.x.value_m + radius_m * math.cos(angle_rad),
            centre.y.value_m + radius_m * math.sin(angle_rad),
        )

    outer = [at(outer_m, a) for a in angles_rad]
    inner = [at(inner_m, a) for a in reversed(angles_rad)]
    return Polygon2D((*outer, *inner))


def seat_rows_arc(
    centre: Point2D,
    *,
    first_row_radius: Length,
    direction: Angle,
    rows: int,
    seats_per_row: int,
    seat_pitch: Length = ROW_SEAT_PITCH,
    row_spacing: Length = ROW_SPACING,
    rise_per_row: Length = NO_RISE,
    base_height: Length = NO_RISE,
    role: SeatRole = SeatRole.LISTEN,
    name_prefix: str = "",
    new_id: Callable[[], UUID] = uuid.uuid4,
) -> SeatingBlock:
    """Return curved rows around ``centre``; every seat faces the centre.

    Row ``r`` lies on the circle of radius ``first_row_radius + r * row_spacing``; its seats are
    ``seat_pitch`` apart along the arc, centred on ``direction`` (seen from the centre) and
    numbered counter-clockwise. With ``rise_per_row > 0`` each row gets a flat step shaped as an
    annular sector; all steps span the same angle (that of the first, widest-angle row) so that
    neighbouring steps share an edge.

    Raises:
        InvalidLayoutError: As :func:`seat_rows_straight`; also if the radius is not positive, a
            row would wrap all the way round, or the first step would reach the centre.
    """
    options = _RowOptions(rows, seats_per_row, seat_pitch, row_spacing, rise_per_row, base_height)
    options.check()
    _require_positive(first_row_radius, "first_row_radius")
    pitch_m, spacing_m, radius_m = seat_pitch.value_m, row_spacing.value_m, first_row_radius.value_m
    half_span_rad = seats_per_row * pitch_m / (2 * radius_m)
    if half_span_rad >= math.pi:
        msg = f"{seats_per_row} seats do not fit on a {radius_m} m arc"
        raise InvalidLayoutError(msg)
    seats: list[Seat] = []
    for row in range(rows):
        label = _row_label(row)
        row_radius_m = radius_m + row * spacing_m
        step_rad = pitch_m / row_radius_m
        for k in range(seats_per_row):
            angle_rad = direction.rad + (k - (seats_per_row - 1) / 2) * step_rad
            position = Point2D.from_m(
                centre.x.value_m + row_radius_m * math.cos(angle_rad),
                centre.y.value_m + row_radius_m * math.sin(angle_rad),
            )
            seats.append(
                Seat(
                    SeatId(new_id()),
                    f"{name_prefix}{label}{k + 1}",
                    position,
                    Angle.from_rad(angle_rad + math.pi),
                    role,
                )
            )
    if not options.tiered:
        return SeatingBlock(tuple(seats), ())
    if radius_m <= spacing_m / 2:
        msg = f"the first step would reach the centre (radius {radius_m} m)"
        raise InvalidLayoutError(msg)
    angles_rad = [
        direction.rad - half_span_rad + 2 * half_span_rad * k / ARC_SEGMENTS
        for k in range(ARC_SEGMENTS + 1)
    ]
    outlines = [
        _arc_outline(
            centre,
            radius_m + (row - 0.5) * spacing_m,
            radius_m + (row + 0.5) * spacing_m,
            angles_rad,
        )
        for row in range(rows)
    ]
    return SeatingBlock(tuple(seats), _steps(outlines, options, new_id))
