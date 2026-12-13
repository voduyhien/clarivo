"""Which measurements must be taken again after the room changed (ADR-0008, decision P1)."""

import dataclasses
import uuid

import pytest

from clarivo.application.staleness import (
    FINGERPRINT_VERSION,
    ROOM_PART,
    UNKNOWN,
    Staleness,
    assess,
    fingerprint,
)
from clarivo.domain.channels import ChannelMap, LobeInput, OutputChannel
from clarivo.domain.devices import SpeakerId
from clarivo.domain.furniture import Obstacle, ObstacleId
from clarivo.domain.geometry import Angle, Point3D
from clarivo.domain.people import (
    MeasurementPoint,
    MeasurementPointId,
    TalkerPosition,
    TalkerPositionId,
    VocalEffort,
)
from clarivo.domain.plan import Point2D, Polygon2D
from clarivo.domain.room import Room
from clarivo.domain.units import Length
from clarivo.ports.measurement_store import (
    Fingerprint,
    LobeReceiver,
    MeasurementKind,
    OutputSource,
    PathSource,
    Receiver,
    TalkerSource,
    ZoneSource,
)
from clarivo.ports.placement import MicAtPoint, MicAtSeat, MicAtTalkerReference
from room_fixtures import valid_room

POINT = MeasurementPoint(MeasurementPointId(uuid.UUID(int=91)), "P1", Point2D.from_m(4, 1))
TALKER = TalkerPosition(
    TalkerPositionId(uuid.UUID(int=92)), Point2D.from_m(4, 5), Angle.from_deg(270)
)


@pytest.fixture
def room() -> Room:
    base = valid_room()
    return dataclasses.replace(base, measurement_points=(POINT,), talker_positions=(TALKER,))


def _replace_speaker(room: Room, index: int, **changes: object) -> Room:
    speakers = list(room.speakers)
    speakers[index] = dataclasses.replace(speakers[index], **changes)  # type: ignore[arg-type]
    return dataclasses.replace(room, speakers=tuple(speakers))


def _replace_lobe(room: Room, index: int, **changes: object) -> Room:
    array = room.mic_arrays[0]
    lobes = list(array.lobes)
    lobes[index] = dataclasses.replace(lobes[index], **changes)  # type: ignore[arg-type]
    return dataclasses.replace(room, mic_arrays=(dataclasses.replace(array, lobes=tuple(lobes)),))


def _moved(position: Point3D, dx_m: float) -> Point3D:
    return Point3D(Length.from_m(position.x.value_m + dx_m), position.y, position.z)


def _kind(source: PathSource | None) -> MeasurementKind:
    # Only noise and line checks are fingerprinted differently; the other kinds share rules.
    if source is None:
        return MeasurementKind.NOISE
    if isinstance(source, OutputSource):
        return MeasurementKind.LINE_CHECK
    return MeasurementKind.ZONE_TO_LOBE


def _made(room: Room, source: PathSource | None, receivers: tuple[Receiver, ...]) -> Fingerprint:
    return fingerprint(room, _kind(source), source, receivers)


def _stale(
    before: Room, after: Room, source: PathSource | None, receivers: tuple[Receiver, ...]
) -> tuple[str, ...]:
    """Every changed part, invalid or warning."""
    found = assess(after, _made(before, source, receivers))
    return tuple(sorted(found.invalid + found.warnings))


class TestFingerprint:
    def test_parts_are_sorted_and_include_the_room(self, room: Room) -> None:
        zone = room.zones[0]
        lobe = room.mic_arrays[0].lobes[0]
        made = _made(room, ZoneSource(zone.id), (LobeReceiver(lobe.id),))
        keys = [p.key for p in made.parts]
        assert keys == sorted(keys)
        assert keys == sorted([ROOM_PART, f"zone:{zone.id}", f"lobe:{lobe.id}"])

    def test_the_same_room_gives_the_same_fingerprint(self, room: Room) -> None:
        source = ZoneSource(room.zones[0].id)
        receivers: tuple[Receiver, ...] = (MicAtSeat(room.seats[0].id),)
        assert _made(room, source, receivers) == _made(dataclasses.replace(room), source, receivers)

    def test_a_missing_object_is_recorded_as_absent(self, room: Room) -> None:
        made = _made(room, TalkerSource(TalkerPositionId(uuid.uuid4())), ())
        assert [p.digest for p in made.parts if p.key.startswith("talker:")] == ["absent"]


class TestP1Table:
    """Decision P1 (proposed, docs/decisions/2026-12-13-phase3-before-gates.md)."""

    def test_moving_a_speaker_stales_its_zone_only(self, room: Room) -> None:
        moved = _replace_speaker(room, 0, position=_moved(room.speakers[0].position, 0.5))
        zone_a, zone_b = room.zones
        lobe = LobeReceiver(room.mic_arrays[0].lobes[0].id)
        assert _stale(room, moved, ZoneSource(zone_a.id), (lobe,)) == (f"zone:{zone_a.id}",)
        assert _stale(room, moved, ZoneSource(zone_b.id), (lobe,)) == ()

    def test_another_loudspeaker_model_stales_its_zone(self, room: Room) -> None:
        changed = _replace_speaker(room, 0, model="AD-C4T")
        zone = room.zones[0]
        assert _stale(room, changed, ZoneSource(zone.id), ()) == (f"zone:{zone.id}",)

    def test_rewiring_a_zone_stales_it(self, room: Room) -> None:
        zone = room.zones[0]
        rewired = dataclasses.replace(
            zone, output_channels=(OutputChannel(9, zone.output_channels[0].speaker_ids),)
        )
        after = dataclasses.replace(room, zones=(rewired, room.zones[1]))
        assert _stale(room, after, ZoneSource(zone.id), ()) == (f"zone:{zone.id}",)

    def test_moving_a_lobe_stales_its_paths_only(self, room: Room) -> None:
        lobe_a, lobe_b = room.mic_arrays[0].lobes
        aimed = _replace_lobe(room, 0, aim_point=Point2D.from_m(2.5, 3.0))
        zone = ZoneSource(room.zones[0].id)
        assert _stale(room, aimed, zone, (LobeReceiver(lobe_a.id),)) == (f"lobe:{lobe_a.id}",)
        assert _stale(room, aimed, zone, (LobeReceiver(lobe_b.id),)) == ()

    def test_moving_the_array_stales_every_lobe(self, room: Room) -> None:
        array = room.mic_arrays[0]
        moved = dataclasses.replace(
            room, mic_arrays=(dataclasses.replace(array, position=_moved(array.position, 0.3)),)
        )
        receivers = tuple(LobeReceiver(lobe.id) for lobe in array.lobes)
        stale = _stale(room, moved, ZoneSource(room.zones[0].id), receivers)
        assert stale == tuple(sorted(f"lobe:{lobe.id}" for lobe in array.lobes))

    def test_patching_a_lobe_to_another_input_stales_it(self, room: Room) -> None:
        lobe_a, lobe_b = room.mic_arrays[0].lobes
        repatched = dataclasses.replace(
            room, channel_map=ChannelMap((LobeInput(lobe_a.id, 7), LobeInput(lobe_b.id, 2)))
        )
        zone = ZoneSource(room.zones[0].id)
        assert _stale(room, repatched, zone, (LobeReceiver(lobe_a.id),)) == (f"lobe:{lobe_a.id}",)

    def test_moving_a_talker_stales_its_d_m_and_r(self, room: Room) -> None:
        moved_talker = dataclasses.replace(TALKER, position=Point2D.from_m(4.5, 5))
        after = dataclasses.replace(room, talker_positions=(moved_talker,))
        key = f"talker:{TALKER.id}"
        lobe = LobeReceiver(room.mic_arrays[0].lobes[0].id)
        assert _stale(room, after, TalkerSource(TALKER.id), (lobe,)) == (key,)
        assert _stale(room, after, TalkerSource(TALKER.id), (MicAtPoint(POINT.id),)) == (key,)
        reference = (MicAtTalkerReference(TALKER.id),)
        assert _stale(room, after, TalkerSource(TALKER.id), reference) == (key,)

    def test_moving_a_seat_or_point_stales_what_was_measured_there(self, room: Room) -> None:
        seat = room.seats[0]
        moved_seat = dataclasses.replace(seat, position=Point2D.from_m(2.4, 3.0))
        after = dataclasses.replace(room, seats=(moved_seat, room.seats[1]))
        zone = ZoneSource(room.zones[0].id)
        assert _stale(room, after, zone, (MicAtSeat(seat.id),)) == (f"seat:{seat.id}",)
        assert _stale(room, after, zone, (MicAtSeat(room.seats[1].id),)) == ()
        moved_point = dataclasses.replace(POINT, mic_height_above_floor=Length.from_m(1.0))
        after = dataclasses.replace(room, measurement_points=(moved_point,))
        assert _stale(room, after, zone, (MicAtPoint(POINT.id),)) == (f"point:{POINT.id}",)

    def test_a_change_to_the_room_itself_stales_everything(self, room: Room) -> None:
        column = Obstacle(
            ObstacleId(uuid.uuid4()),
            "column",
            Polygon2D(
                (
                    Point2D.from_m(7, 0),
                    Point2D.from_m(8, 0),
                    Point2D.from_m(8, 1),
                    Point2D.from_m(7, 1),
                )
            ),
        )
        for after in (
            dataclasses.replace(room, obstacles=(column,)),
            dataclasses.replace(room, ceiling_height=Length.from_m(3.5)),
        ):
            for source, receivers in (
                (ZoneSource(room.zones[0].id), (LobeReceiver(room.mic_arrays[0].lobes[0].id),)),
                (TalkerSource(TALKER.id), (MicAtPoint(POINT.id),)),
            ):
                assert _stale(room, after, source, receivers) == (ROOM_PART,)

    def test_rewiring_an_output_stales_its_line_check(self, room: Room) -> None:
        zone = room.zones[0]
        speakers = zone.output_channels[0].speaker_ids + zone.output_channels[1].speaker_ids
        merged = dataclasses.replace(zone, output_channels=(OutputChannel(1, speakers),))
        after = dataclasses.replace(room, zones=(merged, room.zones[1]))
        assert _stale(room, after, OutputSource(1), ()) == ("output:1",)
        assert _stale(room, after, OutputSource(3), ()) == ()

    def test_names_and_notes_stale_nothing(self, room: Room) -> None:
        renamed = _replace_speaker(_replace_lobe(room, 0, name="renamed"), 0, name="renamed")
        renamed = dataclasses.replace(
            renamed,
            name="new name",
            notes="new notes",
            zones=(dataclasses.replace(room.zones[0], name="renamed"), room.zones[1]),
            mic_arrays=(dataclasses.replace(renamed.mic_arrays[0], name="renamed"),),
            seats=(dataclasses.replace(room.seats[0], name="renamed"), room.seats[1]),
            talker_positions=(dataclasses.replace(TALKER, name="renamed"),),
        )
        lobe = LobeReceiver(room.mic_arrays[0].lobes[0].id)
        for source, receivers in (
            (ZoneSource(room.zones[0].id), (lobe, MicAtSeat(room.seats[0].id))),
            (TalkerSource(TALKER.id), (lobe,)),
        ):
            assert _stale(room, renamed, source, receivers) == ()

    def test_deleting_what_was_measured_stales_it(self, room: Room) -> None:
        after = dataclasses.replace(room, seats=room.seats[1:])
        seat = room.seats[0]
        zone = ZoneSource(room.zones[0].id)
        assert _stale(room, after, zone, (MicAtSeat(seat.id),)) == (f"seat:{seat.id}",)

    def test_a_record_without_fingerprint_is_not_judged(self, room: Room) -> None:
        assert assess(room, None) == Staleness(warnings=(UNKNOWN,))


def test_speakers_in_other_zones_do_not_matter(room: Room) -> None:
    # A new loudspeaker added to no zone changes nothing measured through the existing zones.
    extra = dataclasses.replace(room.speakers[0], id=SpeakerId(uuid.uuid4()))
    after = dataclasses.replace(room, speakers=(*room.speakers, extra))
    assert _stale(room, after, ZoneSource(room.zones[0].id), ()) == ()


class TestReviewW1W2:
    """A room change only warns (P1); a line check depends on wiring only."""

    def test_a_room_change_warns_but_keeps_the_measurement(self, room: Room) -> None:
        after = dataclasses.replace(room, ceiling_height=Length.from_m(3.5))
        made = _made(room, ZoneSource(room.zones[0].id), (MicAtPoint(POINT.id),))
        found = assess(after, made)
        assert found == Staleness(warnings=(ROOM_PART,))
        assert found.usable

    def test_a_moved_part_is_invalid(self, room: Room) -> None:
        moved = dataclasses.replace(POINT, position=Point2D.from_m(5, 1))
        after = dataclasses.replace(
            room, measurement_points=(moved,), ceiling_height=Length.from_m(3.5)
        )
        made = _made(room, ZoneSource(room.zones[0].id), (MicAtPoint(POINT.id),))
        found = assess(after, made)
        assert found == Staleness(invalid=(f"point:{POINT.id}",), warnings=(ROOM_PART,))
        assert not found.usable

    def test_line_check_and_noise_ignore_the_room_and_speaker_positions(self, room: Room) -> None:
        after = _replace_speaker(
            dataclasses.replace(room, ceiling_height=Length.from_m(3.5)),
            0,
            position=_moved(room.speakers[0].position, 0.5),
        )
        lobes = (LobeReceiver(room.mic_arrays[0].lobes[0].id),)
        for output in sorted({c.tesira_output for z in room.zones for c in z.output_channels}):
            assert _stale(room, after, OutputSource(output), lobes) == ()
        assert _stale(room, after, None, lobes) == ()

    def test_vocal_effort_is_not_geometry(self, room: Room) -> None:
        louder = dataclasses.replace(TALKER, vocal_effort=VocalEffort.RAISED)
        after = dataclasses.replace(room, talker_positions=(louder,))
        assert _stale(room, after, TalkerSource(TALKER.id), ()) == ()

    def test_other_digest_rules_are_unknown_not_invalid(self, room: Room) -> None:
        made = _made(room, ZoneSource(room.zones[0].id), ())
        older = dataclasses.replace(made, version=FINGERPRINT_VERSION + 1)
        assert assess(room, older) == Staleness(warnings=(UNKNOWN,))
