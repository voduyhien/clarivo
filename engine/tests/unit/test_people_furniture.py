"""Unit tests for seats, talkers, measurement points and furniture (ADR-0014, ADR-0015)."""

import uuid

import pytest
from tolerances import ROUNDING_TOLERANCE

from clarivo.domain.errors import InvalidGeometryError, InvalidLayoutError
from clarivo.domain.floor import FlatFloorRegion, FloorPlan, FloorRegionId
from clarivo.domain.furniture import (
    Board,
    BoardId,
    Lectern,
    LecternId,
    Obstacle,
    ObstacleId,
    Table,
    TableId,
    TableShape,
)
from clarivo.domain.geometry import Angle
from clarivo.domain.heights import SEATED_EAR_HEIGHT, STANDING_MOUTH_HEIGHT, TABLE_TOP_HEIGHT
from clarivo.domain.people import (
    MAX_REPRESENTATIVE_POSITIONS,
    TALKER_REFERENCE_DISTANCE,
    MeasurementPoint,
    MeasurementPointId,
    Seat,
    SeatId,
    SeatRole,
    TalkerArea,
    TalkerAreaId,
    TalkerPosition,
    TalkerPositionId,
    VocalEffort,
    facing_towards,
)
from clarivo.domain.plan import Point2D, Polygon2D, Pose2D
from clarivo.domain.units import Length

# Rigid transforms and polygon centroids: a few ulp on metre-scale values.
COORD_TOLERANCE_M = 1e-12


def _p(x_m: float, y_m: float) -> Point2D:
    return Point2D.from_m(x_m, y_m)


def _m(value_m: float) -> Length:
    return Length.from_m(value_m)


STAGE_FLOOR = FloorPlan(
    (
        FlatFloorRegion(
            FloorRegionId(uuid.uuid4()), "stage", Polygon2D.rectangle(_m(4), _m(4)), _m(0.6)
        ),
    )
)


class TestSeat:
    def test_defaults(self) -> None:
        seat = Seat(SeatId(uuid.uuid4()), "A1", _p(0, 0), Angle.from_deg(90))

        assert seat.role is SeatRole.LISTEN
        assert seat.ear_height_above_floor == SEATED_EAR_HEIGHT
        assert seat.table_id is None

    def test_ear_and_mouth_on_raised_floor(self) -> None:
        seat = Seat(SeatId(uuid.uuid4()), "A1", _p(0, 0), Angle.from_deg(90))

        assert seat.ear_point(STAGE_FLOOR).z.value_m == pytest.approx(1.8, abs=ROUNDING_TOLERANCE)
        assert seat.mouth_point(STAGE_FLOOR).z.value_m == pytest.approx(1.8, abs=ROUNDING_TOLERANCE)

    def test_moved_rotates_position_and_facing(self) -> None:
        seat = Seat(SeatId(uuid.uuid4()), "A1", _p(1, 0), Angle.from_deg(0))

        moved = seat.moved(Pose2D(_p(0, 0), Angle.from_deg(90)))

        assert moved.position.x.value_m == pytest.approx(0.0, abs=COORD_TOLERANCE_M)
        assert moved.position.y.value_m == pytest.approx(1.0, abs=ROUNDING_TOLERANCE)
        assert moved.facing.deg == pytest.approx(90.0, abs=ROUNDING_TOLERANCE)
        assert moved.id == seat.id


class TestTalkers:
    def test_vocal_effort_levels_to_verify(self) -> None:
        # TO VERIFY against IEC 60268-16:2020 (review B15); NORMAL must stay 60 dBA @ 1 m.
        assert [e.level_dba_at_1m for e in VocalEffort] == [54.0, 60.0, 66.0, 72.0]
        assert VocalEffort.NORMAL.level_dba_at_1m == 60.0

    def test_talker_position_defaults(self) -> None:
        talker = TalkerPosition(TalkerPositionId(uuid.uuid4()), _p(0, 0), Angle.from_deg(0))

        assert talker.vocal_effort is VocalEffort.NORMAL
        assert talker.mouth_point(STAGE_FLOOR).z.value_m == pytest.approx(
            0.6 + 1.6, abs=ROUNDING_TOLERANCE
        )

    def test_talker_reference_point_is_1_m_ahead_at_mouth_height(self) -> None:
        # ADR-0010: R is measured 1 m in front of the talker simulator, on its axis.
        talker = TalkerPosition(TalkerPositionId(uuid.uuid4()), _p(1, 1), Angle.from_deg(90))

        point = talker.reference_point(STAGE_FLOOR)

        assert TALKER_REFERENCE_DISTANCE.value_m == 1.0
        assert point.x.value_m == pytest.approx(1.0, abs=ROUNDING_TOLERANCE)
        assert point.y.value_m == pytest.approx(2.0, abs=ROUNDING_TOLERANCE)
        assert point.z == talker.mouth_point(STAGE_FLOOR).z

    def test_measurement_point_height(self) -> None:
        point = MeasurementPoint(MeasurementPointId(uuid.uuid4()), "P1", _p(10, 10))

        assert point.mic_point(STAGE_FLOOR).z.value_m == pytest.approx(1.2, abs=ROUNDING_TOLERANCE)


def _strip() -> TalkerArea:
    # 4 m wide, 1.5 m deep strip in front of a board on the y = 0 wall.
    outline = Polygon2D((_p(0, 0.2), _p(4, 0.2), _p(4, 1.7), _p(0, 1.7)))
    return TalkerArea(TalkerAreaId(uuid.uuid4()), "teacher", outline)


BOARD = Board(BoardId(uuid.uuid4()), "whiteboard", _p(0.5, 0), _p(3.5, 0), Angle.from_deg(90))


class TestTalkerArea:
    def test_default_mouth_height_is_standing(self) -> None:
        assert _strip().mouth_height_above_floor == STANDING_MOUTH_HEIGHT

    def test_one_position_is_the_centroid(self) -> None:
        (only,) = _strip().representative_positions(1, board=BOARD)

        assert only.position.x.value_m == pytest.approx(2.0, abs=ROUNDING_TOLERANCE)
        assert only.position.y.value_m == pytest.approx(0.95, abs=ROUNDING_TOLERANCE)

    def test_three_positions_spread_out(self) -> None:
        centre, first, second = _strip().representative_positions(3, board=BOARD)

        # The second and third picks are boundary points far from the centre and each other.
        assert first.position.distance_to(second.position).value_m >= 4.0 - COORD_TOLERANCE_M
        assert centre.position.distance_to(first.position).value_m > 1.5

    def test_facing_defaults_to_away_from_board(self) -> None:
        positions = _strip().representative_positions(2, board=BOARD)

        assert all(p.facing.deg == pytest.approx(90.0, abs=ROUNDING_TOLERANCE) for p in positions)
        assert all(p.mouth_height_above_floor == STANDING_MOUTH_HEIGHT for p in positions)

    def test_explicit_facing_wins(self) -> None:
        area = TalkerArea(
            TalkerAreaId(uuid.uuid4()),
            "t",
            Polygon2D.rectangle(_m(2), _m(1)),
            facing=Angle.from_deg(45),
        )

        assert area.representative_positions(1)[0].facing.deg == pytest.approx(
            45.0, abs=ROUNDING_TOLERANCE
        )

    def test_needs_a_facing(self) -> None:
        with pytest.raises(InvalidLayoutError):
            _strip().representative_positions(1)

    @pytest.mark.parametrize("count", [0, MAX_REPRESENTATIVE_POSITIONS + 1])
    def test_rejects_bad_count(self, count: int) -> None:
        with pytest.raises(InvalidLayoutError):
            _strip().representative_positions(count, board=BOARD)

    def test_concave_area_starts_inside(self) -> None:
        l_shape = Polygon2D((_p(0, 0), _p(4, 0), _p(4, 1), _p(1, 1), _p(1, 4), _p(0, 4)))
        area = TalkerArea(TalkerAreaId(uuid.uuid4()), "L", l_shape, facing=Angle.from_deg(0))

        (first,) = area.representative_positions(1)

        assert l_shape.contains(first.position)


class TestFurniture:
    def test_rectangle_footprint_follows_pose(self) -> None:
        table = Table.rectangle(_m(2), _m(1), Pose2D(_p(5, 5), Angle.from_deg(90)))

        footprint = table.footprint()

        assert footprint.contains(_p(5, 5.9))
        assert not footprint.contains(_p(5.9, 5))
        assert table.top_height == TABLE_TOP_HEIGHT

    def test_round_and_oval(self) -> None:
        assert Table.round(_m(1.8), Pose2D.identity()).footprint().contains(_p(0.85, 0))
        assert not Table.oval(_m(3), _m(1), Pose2D.identity()).footprint().contains(_p(0, 0.6))

    def test_u_shape_has_an_open_middle(self) -> None:
        u = Table.u_shape(_m(6), _m(4.5), _m(0.8), Pose2D.identity())

        assert not u.footprint().contains(_p(0, 0.5))  # inside the U
        assert u.footprint().contains(_p(0, -2.0))  # on the base

    def test_u_shape_rejects_arms_too_deep(self) -> None:
        with pytest.raises(InvalidGeometryError):
            Table.u_shape(_m(1.5), _m(4), _m(0.8), Pose2D.identity())

    def test_custom_polygon(self) -> None:
        triangle = Polygon2D((_p(0, 0), _p(2, 0), _p(1, 1)))

        table = Table.polygon(triangle, Pose2D(_p(10, 0), Angle.from_deg(0)))

        assert table.footprint().contains(_p(11, 0.5))

    def test_square_is_square(self) -> None:
        table = Table.square(_m(1.2), Pose2D.identity())

        assert table.width == table.depth == _m(1.2)

    def test_board_needs_length(self) -> None:
        with pytest.raises(InvalidGeometryError):
            Board(BoardId(uuid.uuid4()), "b", _p(1, 1), _p(1, 1), Angle.from_deg(0))

    def test_lectern_and_obstacle_footprints(self) -> None:
        lectern = Lectern(LecternId(uuid.uuid4()), "lectern", Pose2D(_p(3, 3), Angle.from_deg(0)))
        column = Obstacle(ObstacleId(uuid.uuid4()), "column", Polygon2D.rectangle(_m(0.4), _m(0.4)))

        assert lectern.footprint().contains(_p(3, 3))
        assert lectern.facing.deg == 0.0
        assert column.outline.contains(_p(0, 0))


class TestInvalidFurniture:
    def test_rejects_non_positive_size(self) -> None:
        with pytest.raises(InvalidGeometryError):
            Table.rectangle(Length.zero(), _m(1), Pose2D.identity())

    def test_u_shape_needs_arm_width(self) -> None:
        with pytest.raises(InvalidGeometryError):
            Table(TableId(uuid.uuid4()), "u", TableShape.U_SHAPE, Pose2D.identity(), _m(4), _m(3))

    def test_polygon_needs_outline(self) -> None:
        with pytest.raises(InvalidGeometryError):
            Table(TableId(uuid.uuid4()), "p", TableShape.POLYGON, Pose2D.identity(), _m(4), _m(3))


def test_triangle_area_offers_at_most_seven_positions() -> None:
    triangle = Polygon2D((_p(0, 0), _p(2, 0), _p(1, 1)))
    area = TalkerArea(TalkerAreaId(uuid.uuid4()), "tri", triangle, facing=Angle.from_deg(0))

    assert len(area.representative_positions(7)) == 7
    with pytest.raises(InvalidLayoutError):
        area.representative_positions(8)


def test_facing_towards() -> None:
    assert facing_towards(_p(1, 1), _p(1, 3)).deg == pytest.approx(90.0, abs=ROUNDING_TOLERANCE)
