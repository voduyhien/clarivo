"""Unit tests for room validation: every rule has a failing and a passing case (B14, B18)."""

import dataclasses
import uuid

import pytest
from room_fixtures import lobe, m, p, speak_seat, speaker, valid_room

from clarivo.domain.channels import ChannelMap, LobeInput, OutputChannel, SpeakerZone, ZoneId
from clarivo.domain.devices import LobeId, MicArray, MicArrayId
from clarivo.domain.floor import FlatFloorRegion, FloorPlan, FloorRegionId
from clarivo.domain.furniture import Lectern, LecternId, Obstacle, ObstacleId, Table
from clarivo.domain.geometry import Angle, Point3D
from clarivo.domain.limits import (
    MAX_LOBES_TOTAL,
    MAX_MEASUREMENT_POINTS,
    MAX_MIC_ARRAYS,
    MAX_SEATS_WITHOUT_WARNING,
    MAX_SPEAKERS,
    MAX_TALKER_POSITIONS,
    MAX_ZONES,
    MIN_SPEAKERS,
    MIN_ZONES,
)
from clarivo.domain.people import (
    MeasurementPoint,
    MeasurementPointId,
    Seat,
    SeatId,
    TalkerPosition,
    TalkerPositionId,
)
from clarivo.domain.plan import Polygon2D, Pose2D
from clarivo.domain.room import DesignCounts, Room
from clarivo.domain.validation import IssueCode, Severity, validate_room


def _codes(room: Room) -> frozenset[IssueCode]:
    return validate_room(room).codes


def test_codes_are_immutable() -> None:
    assert isinstance(validate_room(valid_room()).codes, frozenset)


def _two_zones(room: Room) -> tuple[SpeakerZone, ...]:
    ids = [s.id for s in room.speakers]
    half = len(ids) // 2
    halves = ((0, ids[:half]), (half, ids[half:]))
    return tuple(
        SpeakerZone(
            ZoneId(uuid.uuid4()),
            f"z{first}",
            tuple(OutputChannel(first + i + 1, (sid,)) for i, sid in enumerate(chunk)),
        )
        for first, chunk in halves
    )


def _with_speakers(count: int) -> Room:
    room = valid_room()
    speakers = tuple(speaker(0.5 + 0.15 * k, 0.5, f"S{k}") for k in range(count))
    room = dataclasses.replace(room, speakers=speakers)
    return dataclasses.replace(room, zones=_two_zones(room))


def _arrays(count: int, lobes_each: int) -> Room:
    room = valid_room()
    arrays = tuple(
        MicArray(
            MicArrayId(uuid.uuid4()),
            f"MXA{k}",
            Point3D(m(4), m(3), m(3)),
            Angle.from_deg(0),
            tuple(lobe(4, 3) for _ in range(lobes_each)),
        )
        for k in range(count)
    )
    lobe_inputs = tuple(
        LobeInput(lb.id, i + 1) for i, lb in enumerate(lb for a in arrays for lb in a.lobes)
    )
    return dataclasses.replace(room, mic_arrays=arrays, channel_map=ChannelMap(lobe_inputs))


class TestReport:
    def test_valid_room_has_no_issue(self) -> None:
        report = validate_room(valid_room())

        assert report.issues == ()
        assert not report.has_errors

    def test_issue_lists_objects_and_vietnamese_message(self) -> None:
        room = dataclasses.replace(valid_room(), zones=valid_room().zones[:1])

        report = validate_room(room)

        assert report.has_errors
        issue = next(i for i in report.errors if i.code is IssueCode.ZONE_COUNT)
        assert issue.severity is Severity.ERROR
        assert "zone" in issue.message
        assert report.warnings == ()


class TestCounts:
    @pytest.mark.parametrize(
        ("count", "bad"),
        [(0, True), (1, False), (MAX_MIC_ARRAYS, False), (MAX_MIC_ARRAYS + 1, True)],
    )
    def test_mic_array_count(self, count: int, bad: bool) -> None:
        assert (IssueCode.MIC_ARRAY_COUNT in _codes(_arrays(count, 1))) is bad

    @pytest.mark.parametrize(
        ("count", "bad"),
        [
            (MIN_SPEAKERS - 1, True),
            (MIN_SPEAKERS, False),
            (MAX_SPEAKERS, False),
            (MAX_SPEAKERS + 1, True),
        ],
    )
    def test_speaker_count(self, count: int, bad: bool) -> None:
        assert (IssueCode.SPEAKER_COUNT in _codes(_with_speakers(count))) is bad

    @pytest.mark.parametrize(
        ("count", "bad"),
        [(MIN_ZONES - 1, True), (MIN_ZONES, False), (MAX_ZONES, False), (MAX_ZONES + 1, True)],
    )
    def test_zone_count(self, count: int, bad: bool) -> None:
        room = _with_speakers(MAX_SPEAKERS)
        ids = [s.id for s in room.speakers]
        chunks = [ids[k::count] for k in range(count)] if count else []
        zones = tuple(
            SpeakerZone(ZoneId(uuid.uuid4()), f"z{k}", (OutputChannel(k + 1, tuple(chunk)),))
            for k, chunk in enumerate(chunks)
        )
        assert (IssueCode.ZONE_COUNT in _codes(dataclasses.replace(room, zones=zones))) is bad

    def test_lobe_total(self) -> None:
        assert IssueCode.LOBE_TOTAL not in _codes(_arrays(MAX_MIC_ARRAYS, 8))
        assert MAX_LOBES_TOTAL == MAX_MIC_ARRAYS * 8
        # 11 arrays x 8 lobes = 88 > 80 (also too many arrays, reported separately).
        assert IssueCode.LOBE_TOTAL in _codes(_arrays(MAX_MIC_ARRAYS + 1, 8))

    @pytest.mark.parametrize(
        ("count", "bad"), [(MAX_TALKER_POSITIONS, False), (MAX_TALKER_POSITIONS + 1, True)]
    )
    def test_talker_position_count(self, count: int, bad: bool) -> None:
        talkers = tuple(
            TalkerPosition(TalkerPositionId(uuid.uuid4()), p(4, 3), Angle.from_deg(0))
            for _ in range(count)
        )
        room = dataclasses.replace(valid_room(), talker_positions=talkers)
        assert (IssueCode.TALKER_POSITION_COUNT in _codes(room)) is bad

    @pytest.mark.parametrize(
        ("count", "bad"), [(MAX_MEASUREMENT_POINTS, False), (MAX_MEASUREMENT_POINTS + 1, True)]
    )
    def test_measurement_point_count(self, count: int, bad: bool) -> None:
        points = tuple(
            MeasurementPoint(MeasurementPointId(uuid.uuid4()), f"P{k}", p(4, 3))
            for k in range(count)
        )
        room = dataclasses.replace(valid_room(), measurement_points=points)
        assert (IssueCode.MEASUREMENT_POINT_COUNT in _codes(room)) is bad

    @pytest.mark.parametrize(
        ("count", "bad"),
        [(MAX_SEATS_WITHOUT_WARNING, False), (MAX_SEATS_WITHOUT_WARNING + 1, True)],
    )
    def test_seat_count_is_only_a_warning(self, count: int, bad: bool) -> None:
        seats = tuple(
            Seat(SeatId(uuid.uuid4()), f"L{k}", p(4, 1), Angle.from_deg(90)) for k in range(count)
        )
        report = validate_room(dataclasses.replace(valid_room(), seats=seats))
        assert (IssueCode.SEAT_COUNT in {i.code for i in report.warnings}) is bad
        assert IssueCode.SEAT_COUNT not in {i.code for i in report.errors}


class TestChannels:
    def test_duplicate_tesira_input(self) -> None:
        room = valid_room()
        a, b = (lb.id for lb in room.mic_arrays[0].lobes)
        room = dataclasses.replace(room, channel_map=ChannelMap((LobeInput(a, 1), LobeInput(b, 1))))
        assert IssueCode.DUPLICATE_TESIRA_INPUT in _codes(room)

    def test_duplicate_tesira_output_across_zones(self) -> None:
        room = valid_room()
        left, right = room.zones
        right = dataclasses.replace(right, output_channels=(OutputChannel(1, right.speaker_ids),))
        assert IssueCode.DUPLICATE_TESIRA_OUTPUT in _codes(
            dataclasses.replace(room, zones=(left, right))
        )

    def test_lobe_without_input(self) -> None:
        room = valid_room()
        first = room.mic_arrays[0].lobes[0].id
        room = dataclasses.replace(room, channel_map=ChannelMap((LobeInput(first, 1),)))
        assert IssueCode.LOBE_WITHOUT_INPUT in _codes(room)

    def test_channel_map_lobe_must_belong_to_an_array(self) -> None:
        room = valid_room()
        stray = LobeInput(LobeId(uuid.uuid4()), 9)
        room = dataclasses.replace(
            room, channel_map=ChannelMap((*room.channel_map.lobe_inputs, stray))
        )
        assert IssueCode.LOBE_NOT_IN_ARRAY in _codes(room)

    def test_speaker_in_no_zone(self) -> None:
        room = valid_room()
        room = dataclasses.replace(room, speakers=(*room.speakers, speaker(4, 1, "S5")))
        assert IssueCode.SPEAKER_ZONE_MEMBERSHIP in _codes(room)

    def test_speaker_in_two_zones(self) -> None:
        room = valid_room()
        left, right = room.zones
        shared = room.speakers[0].id
        right = dataclasses.replace(
            right, output_channels=(*right.output_channels, OutputChannel(5, (shared,)))
        )
        assert IssueCode.SPEAKER_ZONE_MEMBERSHIP in _codes(
            dataclasses.replace(room, zones=(left, right))
        )

    def test_zone_names_an_unknown_speaker(self) -> None:
        room = valid_room()
        left, right = room.zones
        ghost = speaker(0, 0).id
        right = dataclasses.replace(
            right, output_channels=(*right.output_channels, OutputChannel(5, (ghost,)))
        )
        assert IssueCode.UNKNOWN_SPEAKER in _codes(dataclasses.replace(room, zones=(left, right)))

    def test_shared_output_channel_is_a_warning(self) -> None:
        room = valid_room()
        left, right = room.zones
        s3, s4 = right.speaker_ids
        right = dataclasses.replace(right, output_channels=(OutputChannel(3, (s3, s4)),))
        report = validate_room(dataclasses.replace(room, zones=(left, right)))
        assert [i.code for i in report.issues] == [IssueCode.SHARED_OUTPUT_CHANNEL]
        assert report.issues[0].object_ids == (s3, s4)


class TestIdentityAndNames:
    def test_duplicate_id(self) -> None:
        room = valid_room()
        clone = dataclasses.replace(room.seats[0], name="other")
        report = validate_room(dataclasses.replace(room, seats=(*room.seats, clone)))
        assert IssueCode.DUPLICATE_ID in report.codes

    def test_duplicate_seat_name(self) -> None:
        room = valid_room()
        twin = speak_seat(2.2, 3.0, room.seats[0].name)
        assert IssueCode.DUPLICATE_SEAT_NAME in _codes(
            dataclasses.replace(room, seats=(*room.seats, twin))
        )


class TestGeometry:
    def test_overlapping_floor_regions(self) -> None:
        def region(x_m: float) -> FlatFloorRegion:
            outline = Polygon2D((p(x_m, 0), p(x_m + 2, 0), p(x_m + 2, 2), p(x_m, 2)))
            return FlatFloorRegion(FloorRegionId(uuid.uuid4()), "r", outline, m(0.2))

        touching = FloorPlan((region(0), region(2)))
        overlapping = FloorPlan((region(0), region(1)))
        assert IssueCode.FLOOR_REGIONS_OVERLAP not in _codes(
            dataclasses.replace(valid_room(), floor=touching)
        )
        assert IssueCode.FLOOR_REGIONS_OVERLAP in _codes(
            dataclasses.replace(valid_room(), floor=overlapping)
        )

    def test_seat_overlapping_a_table(self) -> None:
        table = Table.rectangle(m(1.0), m(0.6), Pose2D(p(2.1, 3.5), Angle.from_deg(0)))
        far = Table.rectangle(m(1.0), m(0.6), Pose2D(p(2.1, 4.0), Angle.from_deg(0)))
        # Seat A1 at (2.1, 3.0): 0.2 m from the near table (< 0.25 m), 0.7 m from the far one.
        assert IssueCode.SEAT_OVERLAPS_FURNITURE in _codes(
            dataclasses.replace(valid_room(), tables=(table,))
        )
        assert IssueCode.SEAT_OVERLAPS_FURNITURE not in _codes(
            dataclasses.replace(valid_room(), tables=(far,))
        )

    def test_seat_overlapping_an_obstacle_or_lectern(self) -> None:
        column = Obstacle(
            ObstacleId(uuid.uuid4()),
            "column",
            Polygon2D((p(2, 2.9), p(2.2, 2.9), p(2.2, 3.1), p(2, 3.1))),
        )
        lectern = Lectern(
            LecternId(uuid.uuid4()), "lectern", Pose2D(p(5.9, 3.0), Angle.from_deg(0))
        )
        assert IssueCode.SEAT_OVERLAPS_FURNITURE in _codes(
            dataclasses.replace(valid_room(), obstacles=(column,))
        )
        assert IssueCode.SEAT_OVERLAPS_FURNITURE in _codes(
            dataclasses.replace(valid_room(), lecterns=(lectern,))
        )

    def test_talker_not_covered(self) -> None:
        room = valid_room()
        lost = speak_seat(4.0, 0.5, "lost")
        report = validate_room(dataclasses.replace(room, seats=(*room.seats, lost)))
        issue = next(i for i in report.warnings if i.code is IssueCode.TALKER_NOT_COVERED)
        assert issue.object_ids == (lost.id,)

    def test_talker_position_not_covered(self) -> None:
        lost = TalkerPosition(TalkerPositionId(uuid.uuid4()), p(4.0, 0.5), Angle.from_deg(90))
        report = validate_room(dataclasses.replace(valid_room(), talker_positions=(lost,)))
        assert IssueCode.TALKER_NOT_COVERED in report.codes


class TestDesignCounts:
    def test_matching_counts(self) -> None:
        room = dataclasses.replace(
            valid_room(), design_counts=DesignCounts(speakers=4, mic_arrays=1)
        )
        assert IssueCode.COUNT_MISMATCH not in _codes(room)

    @pytest.mark.parametrize("counts", [DesignCounts(speakers=6), DesignCounts(mic_arrays=2)])
    def test_mismatch_is_a_warning(self, counts: DesignCounts) -> None:
        report = validate_room(dataclasses.replace(valid_room(), design_counts=counts))
        assert [i.code for i in report.warnings] == [IssueCode.COUNT_MISMATCH]
