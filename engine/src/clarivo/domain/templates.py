"""Room templates: pure factories for common voice-lift rooms (task 0.4, ADR-0015).

A template draws architecture, furniture, seats and talker areas only. It never places
loudspeakers or MXA920 arrays: that is the engineer's design. Every value can be edited after.
Coordinates: room corner at the origin, x along the width, y along the depth; the front wall
(board, stage) is at y = depth and seats face +y.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace
from typing import Final
from uuid import UUID

from clarivo.domain.floor import FlatFloorRegion, FloorPlan, FloorRegionId
from clarivo.domain.furniture import Board, BoardId, Lectern, LecternId, Table
from clarivo.domain.geometry import Angle
from clarivo.domain.people import SEAT_FOOTPRINT_RADIUS, Seat, TalkerArea, TalkerAreaId
from clarivo.domain.plan import Point2D, Polygon2D, Pose2D
from clarivo.domain.room import Room, RoomId
from clarivo.domain.seating import ROW_SPACING, seat_rows_straight, seats_around_table
from clarivo.domain.units import Length

# Seats face the front wall (+y); boards on the front wall face back into the room (-y).
_FACING_FRONT: Final = Angle.from_deg(90.0)
_FACING_BACK: Final = Angle.from_deg(270.0)
_FACING_LEFT_WALL_OUT: Final = Angle.from_deg(0.0)
_UPRIGHT: Final = Angle.from_deg(0.0)

# Classroom (Hiển, 2026-12-03): 10 x 10 x 3.0 m, 121 tablet-arm chairs in 11 rows x 11, a lectern,
# a teacher area 1.5 m deep (0.2 m off the front wall) and an LED screen on the front wall.
# Rows are 0.78 m apart (this template only; auditorium rows keep ROW_SPACING = 0.95 m): the front
# chair just clears the teacher area and the back chair the back wall by SEAT_FOOTPRINT_RADIUS.
CLASSROOM_SIZE_M: Final = (10.0, 10.0, 3.0)
CLASSROOM_ROWS: Final = 11
CLASSROOM_SEATS_PER_ROW: Final = 11
CLASSROOM_ROW_SPACING: Final = Length.from_m(0.78)
TEACHER_AREA_DEPTH_M: Final = 1.5
TEACHER_AREA_WALL_GAP_M: Final = 0.2
TEACHER_AREA_SIDE_MARGIN_M: Final = 1.0
CLASSROOM_SCREEN_WIDTH_M: Final = 4.0
# Lectern on the teacher's right as seen from the class, 1.0 m from the front wall.
CLASSROOM_LECTERN_FROM_RIGHT_WALL_M: Final = 2.0
CLASSROOM_LECTERN_FROM_FRONT_WALL_M: Final = 1.0
# Long-table meeting room: table 4.8 x 1.4 m, 7 + 2 + 7 seats, display on the short left wall.
MEETING_SIZE_M: Final = (8.0, 5.0, 2.8)
MEETING_TABLE_M: Final = (4.8, 1.4)
MEETING_SEATS_PER_SIDE: Final = (7, 2, 7, 0)
# U-table room: U 6 x 4.5 m with 0.8 m arms, open towards the board; seats outside only.
U_ROOM_SIZE_M: Final = (9.0, 7.0, 2.8)
U_TABLE_M: Final = (6.0, 4.5, 0.8)
# Round-table room: one 1.8 m table, 8 seats.
ROUND_ROOM_SIZE_M: Final = (6.0, 6.0, 2.8)
ROUND_TABLE_DIAMETER_M: Final = 1.8
ROUND_TABLE_SEATS: Final = 8
# Auditorium: flat 0.6 m stage 3 m deep; 12 rows x 16 seats; optional 0.15 m rise per row.
AUDITORIUM_SIZE_M: Final = (20.0, 15.0, 6.0)
STAGE_HEIGHT_M: Final = 0.6
STAGE_DEPTH_M: Final = 3.0
STAGE_WIDTH_M: Final = 12.0
AUDITORIUM_ROWS: Final = 12
AUDITORIUM_SEATS_PER_ROW: Final = 16
AUDITORIUM_RISE_PER_ROW_M: Final = 0.15
# Front row: one row spacing plus a 5 cm gap in front of the stage edge, so steps never touch it.
FIRST_ROW_STAGE_GAP_M: Final = 0.05
# Training room: 5 group tables 1.6 x 1.0 m with 2 + 1 + 2 + 1 seats.
TRAINING_SIZE_M: Final = (12.0, 9.0, 3.0)
TRAINING_TABLE_M: Final = (1.6, 1.0)
TRAINING_TABLE_CENTRES_M: Final = ((2.5, 2.5), (6.0, 2.5), (9.5, 2.5), (4.0, 6.0), (8.0, 6.0))
TRAINING_SEATS_PER_SIDE: Final = (2, 1, 2, 1)

IdSource = Callable[[], UUID]


def _p(x_m: float, y_m: float) -> Point2D:
    return Point2D.from_m(x_m, y_m)


def _box(x0_m: float, y0_m: float, x1_m: float, y1_m: float) -> Polygon2D:
    return Polygon2D((_p(x0_m, y0_m), _p(x1_m, y0_m), _p(x1_m, y1_m), _p(x0_m, y1_m)))


def _shell(name: str, size_m: tuple[float, float, float], new_id: IdSource) -> Room:
    width_m, depth_m, ceiling_m = size_m
    return Room(RoomId(new_id()), name, _box(0, 0, width_m, depth_m), Length.from_m(ceiling_m))


def _at(x_m: float, y_m: float, rotation: Angle = _UPRIGHT) -> Pose2D:
    return Pose2D(_p(x_m, y_m), rotation)


def _rect_table(size_m: tuple[float, float], pose: Pose2D, name: str, new_id: IdSource) -> Table:
    width_m, depth_m = size_m
    return Table.rectangle(
        Length.from_m(width_m), Length.from_m(depth_m), pose, name=name, new_id=new_id
    )


def _front_board(
    room: Room, x0_m: float, x1_m: float, new_id: IdSource, *, name: str = "board"
) -> Board:
    depth_m = max(v.y.value_m for v in room.outline.vertices)
    return Board(BoardId(new_id()), name, _p(x0_m, depth_m), _p(x1_m, depth_m), _FACING_BACK)


def classroom(new_id: IdSource = uuid.uuid4) -> Room:
    """Return a classroom: 121 tablet-arm chairs, lectern, teacher area and LED screen."""
    room = _shell("Classroom", CLASSROOM_SIZE_M, new_id)
    width_m, depth_m, _ = CLASSROOM_SIZE_M
    area_back_m = depth_m - TEACHER_AREA_WALL_GAP_M - TEACHER_AREA_DEPTH_M
    block = seat_rows_straight(
        _at(width_m / 2, area_back_m - SEAT_FOOTPRINT_RADIUS.value_m),
        rows=CLASSROOM_ROWS,
        seats_per_row=CLASSROOM_SEATS_PER_ROW,
        row_spacing=CLASSROOM_ROW_SPACING,
        new_id=new_id,
    )
    teacher = TalkerArea(
        TalkerAreaId(new_id()),
        "Teacher",
        _box(
            TEACHER_AREA_SIDE_MARGIN_M,
            area_back_m,
            width_m - TEACHER_AREA_SIDE_MARGIN_M,
            depth_m - TEACHER_AREA_WALL_GAP_M,
        ),
    )
    lectern_pose = _at(
        width_m - CLASSROOM_LECTERN_FROM_RIGHT_WALL_M,
        depth_m - CLASSROOM_LECTERN_FROM_FRONT_WALL_M,
        _FACING_BACK,
    )
    lectern = Lectern(LecternId(new_id()), "Lectern", lectern_pose)
    screen_x0_m = (width_m - CLASSROOM_SCREEN_WIDTH_M) / 2
    screen = _front_board(room, screen_x0_m, width_m - screen_x0_m, new_id, name="LED screen")
    return replace(
        room,
        seats=block.seats,
        lecterns=(lectern,),
        boards=(screen,),
        talker_areas=(teacher,),
    )


def long_table_meeting_room(new_id: IdSource = uuid.uuid4) -> Room:
    """Return a meeting room: one long table, 16 speaking seats, display on the left wall."""
    room = _shell("Meeting room", MEETING_SIZE_M, new_id)
    width_m, depth_m, _ = MEETING_SIZE_M
    table = _rect_table(MEETING_TABLE_M, _at(width_m / 2, depth_m / 2), "Table", new_id)
    seats = seats_around_table(table, per_side=MEETING_SEATS_PER_SIDE, new_id=new_id)
    display = Board(
        BoardId(new_id()), "display", _p(0, 1.5), _p(0, depth_m - 1.5), _FACING_LEFT_WALL_OUT
    )
    return replace(room, tables=(table,), seats=seats, boards=(display,))


def u_table_room(new_id: IdSource = uuid.uuid4) -> Room:
    """Return a U-table room: seats on the outside of the U, open towards the board."""
    room = _shell("U-table room", U_ROOM_SIZE_M, new_id)
    width_m, _, _ = U_ROOM_SIZE_M
    u_width, u_depth, arm = (Length.from_m(v) for v in U_TABLE_M)
    table = Table.u_shape(
        u_width, u_depth, arm, _at(width_m / 2, 3.25), name="U table", new_id=new_id
    )
    seats = seats_around_table(table, new_id=new_id)
    return replace(
        room, tables=(table,), seats=seats, boards=(_front_board(room, 3.0, width_m - 3.0, new_id),)
    )


def round_table_room(new_id: IdSource = uuid.uuid4) -> Room:
    """Return a small room with one round table and 8 speaking seats."""
    room = _shell("Round-table room", ROUND_ROOM_SIZE_M, new_id)
    width_m, depth_m, _ = ROUND_ROOM_SIZE_M
    table = Table.round(
        Length.from_m(ROUND_TABLE_DIAMETER_M),
        _at(width_m / 2, depth_m / 2),
        name="Table",
        new_id=new_id,
    )
    seats = seats_around_table(table, per_side=(ROUND_TABLE_SEATS,), new_id=new_id)
    return replace(room, tables=(table,), seats=seats)


def auditorium(*, tiered: bool = False, new_id: IdSource = uuid.uuid4) -> Room:
    """Return a hall: 0.6 m stage with lectern and talker area, 12 x 16 listening seats.

    Args:
        tiered: Raise each row 0.15 m above the one in front (one flat step per row).
        new_id: Source of ids.
    """
    room = _shell("Auditorium", AUDITORIUM_SIZE_M, new_id)
    width_m, depth_m, _ = AUDITORIUM_SIZE_M
    stage_front_m = depth_m - STAGE_DEPTH_M
    stage_x0_m = (width_m - STAGE_WIDTH_M) / 2
    stage = FlatFloorRegion(
        FloorRegionId(new_id()),
        "Stage",
        _box(stage_x0_m, stage_front_m, width_m - stage_x0_m, depth_m),
        Length.from_m(STAGE_HEIGHT_M),
    )
    first_row_y_m = stage_front_m - ROW_SPACING.value_m - FIRST_ROW_STAGE_GAP_M
    rise = Length.from_m(AUDITORIUM_RISE_PER_ROW_M if tiered else 0.0)
    block = seat_rows_straight(
        _at(width_m / 2, first_row_y_m),
        rows=AUDITORIUM_ROWS,
        seats_per_row=AUDITORIUM_SEATS_PER_ROW,
        rise_per_row=rise,
        new_id=new_id,
    )
    lectern = Lectern(
        LecternId(new_id()),
        "Lectern",
        _at(width_m - stage_x0_m - 2.0, stage_front_m + 1.0, _FACING_BACK),
    )
    presenter = TalkerArea(
        TalkerAreaId(new_id()),
        "Presenter",
        _box(stage_x0_m + 2.0, stage_front_m + 0.3, width_m / 2 + 2.0, depth_m - 0.7),
    )
    return replace(
        room,
        floor=FloorPlan((stage, *block.floor_regions)),
        seats=block.seats,
        lecterns=(lectern,),
        boards=(_front_board(room, 7.0, width_m - 7.0, new_id),),
        talker_areas=(presenter,),
    )


def group_training_room(new_id: IdSource = uuid.uuid4) -> Room:
    """Return a training room: 5 group tables of 6 speaking seats, board at the front."""
    room = _shell("Training room", TRAINING_SIZE_M, new_id)
    width_m, depth_m, _ = TRAINING_SIZE_M
    tables: list[Table] = []
    seats: list[Seat] = []
    for index, (x_m, y_m) in enumerate(TRAINING_TABLE_CENTRES_M):
        letter = chr(ord("A") + index)
        table = _rect_table(TRAINING_TABLE_M, _at(x_m, y_m), f"Group {letter}", new_id)
        tables.append(table)
        seats.extend(
            seats_around_table(
                table, per_side=TRAINING_SEATS_PER_SIDE, name_prefix=letter, new_id=new_id
            )
        )
    trainer = TalkerArea(
        TalkerAreaId(new_id()), "Trainer", _box(3.5, depth_m - 1.7, width_m - 3.5, depth_m - 0.2)
    )
    return replace(
        room,
        tables=tuple(tables),
        seats=tuple(seats),
        boards=(_front_board(room, 4.0, width_m - 4.0, new_id),),
        talker_areas=(trainer,),
    )
