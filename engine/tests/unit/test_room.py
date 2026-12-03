"""Unit tests for the Room and Project aggregates and talker-to-lobe groups."""

import dataclasses
import uuid

import pytest
from room_fixtures import lobe, m, p, speak_seat, valid_room
from tolerances import ROUNDING_TOLERANCE

from clarivo.domain.devices import MicArray, MicArrayId
from clarivo.domain.errors import InvalidGeometryError, InvalidLayoutError
from clarivo.domain.furniture import Table
from clarivo.domain.geometry import Angle, Point3D
from clarivo.domain.people import Seat, SeatId, TalkerPosition, TalkerPositionId
from clarivo.domain.plan import Pose2D
from clarivo.domain.room import DesignCounts, Project, ProjectId
from clarivo.domain.seating import seats_around_table
from clarivo.domain.talkers import TALKER_GROUP_SECOND_POSITION_SPREAD, talker_groups
from clarivo.domain.units import UnitSystem


class TestRoom:
    def test_counts_come_from_the_layout(self) -> None:
        room = valid_room()

        assert room.speaker_count == 4
        assert room.mic_array_count == 1
        assert len(room.lobes) == 2
        assert all(array.id == room.mic_arrays[0].id for array, _ in room.lobes)

    def test_rejects_non_positive_ceiling(self) -> None:
        with pytest.raises(InvalidGeometryError):
            dataclasses.replace(valid_room(), ceiling_height=m(0))

    def test_move_table_moves_its_seats(self) -> None:
        table = Table.rectangle(m(2), m(1), Pose2D(p(4, 3), Angle.from_deg(0)))
        seats = seats_around_table(table, per_side=(1, 0, 1, 0))
        room = dataclasses.replace(valid_room(), tables=(table,), seats=seats)

        moved = room.with_table_moved(table.id, Pose2D(p(4, 4), Angle.from_deg(0)))

        assert moved.tables[0].pose.position == p(4, 4)
        assert moved.seats[0].position.y.value_m == pytest.approx(
            seats[0].position.y.value_m + 1, abs=ROUNDING_TOLERANCE
        )

    def test_move_unknown_table(self) -> None:
        table = Table.rectangle(m(2), m(1), Pose2D.identity())

        with pytest.raises(InvalidLayoutError):
            valid_room().with_table_moved(table.id, Pose2D.identity())

    def test_design_counts_rejects_negative(self) -> None:
        with pytest.raises(InvalidLayoutError):
            DesignCounts(speakers=-1)


class TestProject:
    def test_holds_rooms(self) -> None:
        project = Project(ProjectId(uuid.uuid4()), "Trường A", "Khách A", "Hà Nội", "Hiển")

        updated = project.with_room(valid_room())

        assert project.rooms == ()
        assert len(updated.rooms) == 1
        assert updated.unit_system is UnitSystem.METRIC

    def test_rejects_room_twice(self) -> None:
        room = valid_room()
        project = Project(ProjectId(uuid.uuid4()), "p", "", "", "").with_room(room)

        with pytest.raises(InvalidLayoutError):
            project.with_room(room)


class TestTalkerGroups:
    def test_each_speaking_seat_joins_the_lobe_that_covers_it(self) -> None:
        room = valid_room()

        assignment = talker_groups(room)

        first, second = assignment.groups
        assert first.lobe_id == room.mic_arrays[0].lobes[0].id
        assert first.seat_ids == (room.seats[0].id,)
        assert second.seat_ids == (room.seats[1].id,)
        assert assignment.uncovered_seat_ids == ()

    def test_hand_calculated_coverage_edge(self) -> None:
        # Array at 3.0 m, mouth at 1.2 m: drop 1.8 m; 60 deg beam -> radius 1.8 * tan(30 deg)
        # = 1.039 m around the aim point (2, 3). A seat 1.0 m away is in, 1.1 m away is out.
        room = valid_room()
        inside = speak_seat(3.0, 3.0, "in")
        outside = speak_seat(2.0, 1.9, "out")
        room = dataclasses.replace(room, seats=(inside, outside))

        assignment = talker_groups(room)

        assert [g.seat_ids for g in assignment.groups] == [(inside.id,)]
        assert assignment.uncovered_seat_ids == (outside.id,)

    def test_seat_in_two_lobes_goes_to_the_nearest_aim_point(self) -> None:
        room = valid_room()
        wide_a, wide_b = lobe(2.0, 3.0, 150.0), lobe(6.0, 3.0, 150.0)
        array = dataclasses.replace(room.mic_arrays[0], lobes=(wide_a, wide_b))
        seat = speak_seat(4.5, 3.0, "middle")
        room = dataclasses.replace(room, mic_arrays=(array,), seats=(seat,))

        (group,) = talker_groups(room).groups

        assert group.lobe_id == wide_b.id

    def test_listen_seats_are_ignored(self) -> None:
        room = valid_room()
        listener = Seat(SeatId(uuid.uuid4()), "L1", p(2, 3), Angle.from_deg(90))
        room = dataclasses.replace(room, seats=(listener,))

        assignment = talker_groups(room)

        assert assignment.groups == ()
        assert assignment.uncovered_seat_ids == ()

    def test_representatives(self) -> None:
        # Narrow group: one representative, the seat nearest the aim point.
        # Spread over 1.5 m: a second one, the seat farthest from the aim point.
        room = valid_room()
        wide = lobe(4.0, 3.0, 150.0)
        array = dataclasses.replace(room.mic_arrays[0], lobes=(wide,))
        near, mid, far = speak_seat(4.1, 3, "n"), speak_seat(4.6, 3, "m"), speak_seat(2.0, 3, "f")
        narrow_room = dataclasses.replace(room, mic_arrays=(array,), seats=(near, mid))
        wide_room = dataclasses.replace(room, mic_arrays=(array,), seats=(near, mid, far))

        (narrow,) = talker_groups(narrow_room).groups
        (spread,) = talker_groups(wide_room).groups

        assert narrow.representative_seat_ids == (near.id,)
        assert spread.representative_seat_ids == (near.id, far.id)
        assert m(1.5) == TALKER_GROUP_SECOND_POSITION_SPREAD

    def test_talker_positions_are_checked_too(self) -> None:
        room = valid_room()
        lost = TalkerPosition(TalkerPositionId(uuid.uuid4()), p(7.5, 0.5), Angle.from_deg(90))
        covered = TalkerPosition(TalkerPositionId(uuid.uuid4()), p(2, 3), Angle.from_deg(90))
        room = dataclasses.replace(room, talker_positions=(lost, covered))

        assert talker_groups(room).uncovered_talker_position_ids == (lost.id,)

    def test_no_array_means_every_talker_is_uncovered(self) -> None:
        room = dataclasses.replace(valid_room(), mic_arrays=())

        assert len(talker_groups(room).uncovered_seat_ids) == 2

    def test_array_below_the_mouth_covers_nothing(self) -> None:
        room = valid_room()
        low = MicArray(
            MicArrayId(uuid.uuid4()),
            "table array",
            Point3D(m(2), m(3), m(0.75)),
            Angle.from_deg(0),
            (lobe(2.0, 3.0),),
        )
        room = dataclasses.replace(room, mic_arrays=(low,))

        assert len(talker_groups(room).uncovered_seat_ids) == 2
