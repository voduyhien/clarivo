"""Unit tests for the floor-plan SVG renderer of the CLI."""

import dataclasses
import math
import uuid
import xml.etree.ElementTree as ET

import pytest

from clarivo.cli.plan_svg import PX_PER_M, room_to_svg
from clarivo.domain.floor import FlatFloorRegion, FloorPlan, FloorRegionId, SlopedFloorRegion
from clarivo.domain.furniture import Board, BoardId, Lectern, LecternId, Obstacle, ObstacleId, Table
from clarivo.domain.geometry import Angle
from clarivo.domain.people import Seat, SeatId, SeatRole, TalkerArea, TalkerAreaId
from clarivo.domain.plan import Point2D, Polygon2D, Pose2D
from clarivo.domain.room import Room, RoomId
from clarivo.domain.templates import auditorium, classroom
from clarivo.domain.units import Length, UnitSystem

SVG = "{http://www.w3.org/2000/svg}"
# SVG coordinates are written with 2 decimals.
PX_TOLERANCE = 0.01


def _p(x_m: float, y_m: float) -> Point2D:
    return Point2D.from_m(x_m, y_m)


def _box(x0: float, y0: float, x1: float, y1: float) -> Polygon2D:
    return Polygon2D((_p(x0, y0), _p(x1, y0), _p(x1, y1), _p(x0, y1)))


def _room(**changes: object) -> Room:
    room = Room(RoomId(uuid.uuid4()), "Test room", _box(0, 0, 8, 6), Length.from_m(3.0))
    return dataclasses.replace(room, **changes)  # type: ignore[arg-type]


def _seat(x_m: float, y_m: float, facing_deg: float, role: SeatRole = SeatRole.LISTEN) -> Seat:
    return Seat(SeatId(uuid.uuid4()), "A1", _p(x_m, y_m), Angle.from_deg(facing_deg), role)


def _parse(svg: str) -> ET.Element:
    return ET.fromstring(svg)


def _group(root: ET.Element, group_id: str) -> ET.Element:
    group = root.find(f".//{SVG}g[@id='{group_id}']")
    assert group is not None, group_id
    return group


def _texts(root: ET.Element) -> list[str]:
    return ["".join(t.itertext()) for t in root.iter(f"{SVG}text")]


class TestDocument:
    def test_is_valid_svg_with_all_layers(self) -> None:
        root = _parse(room_to_svg(_room()))

        assert root.tag == f"{SVG}svg"
        for layer in (
            "floor",
            "walls",
            "talker-areas",
            "furniture",
            "boards",
            "seats",
            "dimensions",
            "legend",
        ):
            _group(root, layer)

    def test_names_are_escaped(self) -> None:
        root = _parse(room_to_svg(_room(name='Phòng <A&B> "1"')))

        assert any('Phòng <A&B> "1"' in text for text in _texts(root))

    def test_title_gives_size_ceiling_and_seat_count(self) -> None:
        room = _room(seats=(_seat(4, 3, 90),))

        title = _texts(_parse(room_to_svg(room)))[0]

        assert "8.00 m \u00d7 6.00 m" in title
        assert "trần 3.00 m" in title
        assert "1 ghế" in title


class TestCoordinates:
    def test_y_axis_points_up_the_drawing(self) -> None:
        # Seat near the top wall (y = 5.5) must be drawn above one near the bottom (y = 0.5).
        root = _parse(room_to_svg(_room(seats=(_seat(4, 5.5, 0), _seat(4, 0.5, 0)))))

        top, bottom = _group(root, "seats").iter(f"{SVG}circle")
        assert float(top.get("cy", "nan")) < float(bottom.get("cy", "nan"))
        gap_px = float(bottom.get("cy", "nan")) - float(top.get("cy", "nan"))
        assert gap_px == pytest.approx(5.0 * PX_PER_M, abs=PX_TOLERANCE)

    @pytest.mark.parametrize(
        ("facing_deg", "dx", "dy"), [(0, 1, 0), (90, 0, -1), (180, -1, 0), (270, 0, 1)]
    )
    def test_facing_arrow_points_the_right_way(self, facing_deg: float, dx: int, dy: int) -> None:
        root = _parse(room_to_svg(_room(seats=(_seat(4, 3, facing_deg),))))

        (line,) = _group(root, "seats").iter(f"{SVG}line")
        x1, y1, x2, y2 = (float(line.get(k, "nan")) for k in ("x1", "y1", "x2", "y2"))
        length = math.hypot(x2 - x1, y2 - y1)
        assert ((x2 - x1) / length, (y2 - y1) / length) == pytest.approx((dx, dy), abs=1e-3)


class TestContent:
    def test_seats_are_coloured_by_role(self) -> None:
        seats = (_seat(2, 2, 90), _seat(3, 2, 90), _seat(5, 2, 90, SeatRole.SPEAK_AND_LISTEN))
        root = _parse(room_to_svg(_room(seats=seats)))

        classes = [g.get("class") for g in _group(root, "seats").findall(f"{SVG}g")]
        assert classes == ["seat listen", "seat listen", "seat speak"]
        tooltips = ["".join(t.itertext()) for t in _group(root, "seats").iter(f"{SVG}title")]
        assert tooltips[2] == "A1 — NÓI VÀ NGHE"

    def test_furniture_boards_and_talker_areas(self) -> None:
        table = Table.rectangle(
            Length.from_m(2), Length.from_m(1), Pose2D(_p(4, 3), Angle.from_deg(0)), name="T1"
        )
        lectern = Lectern(LecternId(uuid.uuid4()), "Lectern", Pose2D(_p(6, 5), Angle.from_deg(270)))
        column = Obstacle(ObstacleId(uuid.uuid4()), "Column", _box(0.5, 0.5, 0.9, 0.9))
        board = Board(BoardId(uuid.uuid4()), "Whiteboard", _p(2, 6), _p(6, 6), Angle.from_deg(270))
        area = TalkerArea(TalkerAreaId(uuid.uuid4()), "Teacher", _box(2, 4.5, 6, 5.8))
        room = _room(
            tables=(table,),
            lecterns=(lectern,),
            obstacles=(column,),
            boards=(board,),
            talker_areas=(area,),
        )

        root = _parse(room_to_svg(room))

        assert len(_group(root, "furniture").findall(f"{SVG}polygon")) == 3
        assert len(_group(root, "boards").findall(f"{SVG}line")) == 1
        (area_shape,) = _group(root, "talker-areas").findall(f"{SVG}polygon")
        assert area_shape.get("stroke-dasharray")
        texts = _texts(root)
        assert "Whiteboard" in texts
        assert "Teacher" in texts
        assert "T1 2.00 m \u00d7 1.00 m" in texts

    def test_floor_heights_are_labelled(self) -> None:
        stage = FlatFloorRegion(
            FloorRegionId(uuid.uuid4()), "Stage", _box(0, 4, 8, 6), Length.from_m(0.6)
        )
        slope = SlopedFloorRegion(
            FloorRegionId(uuid.uuid4()),
            "Slope",
            _box(0, 0, 8, 4),
            0,
            2,
            Length.zero(),
            Length.from_m(0.45),
        )
        root = _parse(room_to_svg(_room(floor=FloorPlan((stage, slope)))))

        texts = _texts(_group(root, "floor"))
        assert "Stage +0.60 m" in texts
        assert "Slope 0.00 m → 0.45 m" in texts

    def test_board_label_runs_along_a_side_wall(self) -> None:
        board = Board(BoardId(uuid.uuid4()), "Display", _p(0, 1), _p(0, 5), Angle.from_deg(0))

        root = _parse(room_to_svg(_room(boards=(board,))))

        (label,) = _group(root, "boards").iter(f"{SVG}text")
        assert "rotate(-90" in label.get("transform", "")

    def test_table_label_too_wide_for_the_table_keeps_only_the_name(self) -> None:
        table = Table.rectangle(
            Length.from_m(1.6),
            Length.from_m(1),
            Pose2D(_p(4, 3), Angle.from_deg(0)),
            name="Group A",
        )

        root = _parse(room_to_svg(_room(tables=(table,))))

        assert _texts(_group(root, "furniture")) == ["Group A"]
        (tooltip,) = _group(root, "furniture").iter(f"{SVG}title")
        assert "".join(tooltip.itertext()) == "Group A 1.60 m \u00d7 1.00 m"

    def test_room_dimensions(self) -> None:
        texts = _texts(_group(_parse(room_to_svg(_room())), "dimensions"))

        assert texts == ["8.00 m", "6.00 m"]

    def test_imperial_dimensions(self) -> None:
        texts = _texts(
            _group(_parse(room_to_svg(_room(), unit_system=UnitSystem.IMPERIAL)), "dimensions")
        )

        assert texts == ["26' 3\"", "19' 8-1/4\""]


class TestTemplates:
    def test_classroom_draws_every_seat(self) -> None:
        room = classroom()

        root = _parse(room_to_svg(room))

        assert len(_group(root, "seats").findall(f"{SVG}g")) == 121
        assert "LED screen" in _texts(root)

    def test_tiered_auditorium_labels_every_step(self) -> None:
        root = _parse(room_to_svg(auditorium(tiered=True)))

        labels = _texts(_group(root, "floor"))
        assert "Stage +0.60 m" in labels
        assert "Row L +1.65 m" in labels
