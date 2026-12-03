"""Unit tests for loudspeakers, MXA920 arrays, lobes, zones and the channel map."""

import math
import uuid

import pytest
from tolerances import ROUNDING_TOLERANCE

from clarivo.domain.channels import ChannelMap, LobeInput, OutputChannel, SpeakerZone, ZoneId
from clarivo.domain.devices import (
    MXA920_MAX_LOBES,
    Lobe,
    LobeId,
    MicArray,
    MicArrayId,
    Speaker,
    SpeakerId,
)
from clarivo.domain.errors import InvalidAngleError, InvalidLayoutError
from clarivo.domain.floor import FlatFloorRegion, FloorPlan, FloorRegionId
from clarivo.domain.geometry import Angle, Direction3D, Point3D
from clarivo.domain.heights import SEATED_MOUTH_HEIGHT
from clarivo.domain.plan import Point2D, Polygon2D
from clarivo.domain.units import Length

# tan() of a float angle: relative error of a few ulp; 1e-12 m on metre-scale radii is wide.
RADIUS_TOLERANCE_M = 1e-12


def _speaker_id() -> SpeakerId:
    return SpeakerId(uuid.uuid4())


def _lobe(width_deg: float = 60.0) -> Lobe:
    return Lobe(LobeId(uuid.uuid4()), "lobe", Point2D.from_m(2.0, 3.0), width_deg)


def _array(lobes: tuple[Lobe, ...] = (), height_m: float = 3.0) -> MicArray:
    position = Point3D(Length.from_m(2.0), Length.from_m(2.0), Length.from_m(height_m))
    return MicArray(MicArrayId(uuid.uuid4()), "MXA920-1", position, Angle.from_deg(0.0), lobes)


class TestSpeaker:
    def test_stores_absolute_position_and_aim(self) -> None:
        aim = Direction3D.from_angles(Angle.from_deg(90.0), elevation_deg=-30.0)
        position = Point3D(Length.from_m(1), Length.from_m(2), Length.from_m(3.2))

        speaker = Speaker(_speaker_id(), "S1", position, aim, model="ceiling 6.5in")

        assert speaker.position.z == Length.from_m(3.2)
        assert speaker.aim.elevation_deg == pytest.approx(-30.0, abs=ROUNDING_TOLERANCE)


class TestLobe:
    def test_default_aim_height_is_seated_mouth(self) -> None:
        assert _lobe().aim_height_above_floor == SEATED_MOUTH_HEIGHT == Length.from_m(1.2)

    def test_coverage_radius_hand_calculation(self) -> None:
        # Array at 3.0 m, mouth at 1.2 m: drop 1.8 m; 90 deg beam -> radius 1.8 * tan(45 deg).
        radius = _lobe(90.0).coverage_radius(Length.from_m(3.0), Length.from_m(1.2))

        assert radius.value_m == pytest.approx(1.8, abs=RADIUS_TOLERANCE_M)

    def test_coverage_radius_is_zero_at_or_above_the_array(self) -> None:
        assert _lobe().coverage_radius(Length.from_m(3.0), Length.from_m(3.5)) == Length.zero()

    def test_aim_point_on_raised_floor(self) -> None:
        stage = FlatFloorRegion(
            FloorRegionId(uuid.uuid4()),
            "stage",
            Polygon2D.rectangle(Length.from_m(10), Length.from_m(10)),
            Length.from_m(0.6),
        )
        floor = FloorPlan((stage,))

        point = _lobe().aim_point_3d(floor)

        assert point.z.value_m == pytest.approx(
            1.8, abs=ROUNDING_TOLERANCE
        )  # 0.6 m stage + 1.2 m seated mouth

    @pytest.mark.parametrize("width_deg", [0.0, 180.0, -10.0, math.nan])
    def test_rejects_bad_beam_width(self, width_deg: float) -> None:
        with pytest.raises(InvalidAngleError):
            _lobe(width_deg)


class TestMicArray:
    def test_holds_up_to_eight_lobes(self) -> None:
        array = _array(tuple(_lobe() for _ in range(MXA920_MAX_LOBES)))

        assert len(array.lobes) == MXA920_MAX_LOBES == 8

    def test_rejects_ninth_lobe(self) -> None:
        full = _array(tuple(_lobe() for _ in range(MXA920_MAX_LOBES)))

        with pytest.raises(InvalidLayoutError):
            full.with_lobe(_lobe())

    def test_rejects_duplicate_lobe_ids(self) -> None:
        lobe = _lobe()

        with pytest.raises(InvalidLayoutError):
            _array((lobe, lobe))

    def test_with_lobe_returns_new_array(self) -> None:
        empty = _array()
        lobe = _lobe()

        updated = empty.with_lobe(lobe)

        assert updated.lobes == (lobe,)
        assert empty.lobes == ()

    def test_coverage_radius_uses_array_height(self) -> None:
        lobe = _lobe(90.0)
        array = _array((lobe,), height_m=4.2)

        radius = array.coverage_radius(lobe, Length.from_m(1.2))

        assert radius.value_m == pytest.approx(3.0, abs=RADIUS_TOLERANCE_M)


class TestChannels:
    def test_output_channel_shared_flag(self) -> None:
        single = OutputChannel(1, (_speaker_id(),))
        shared = OutputChannel(2, (_speaker_id(), _speaker_id()))

        assert not single.is_shared
        assert shared.is_shared

    @pytest.mark.parametrize("number", [0, -1])
    def test_output_channel_number_starts_at_one(self, number: int) -> None:
        with pytest.raises(InvalidLayoutError):
            OutputChannel(number, (_speaker_id(),))

    def test_output_channel_needs_a_speaker(self) -> None:
        with pytest.raises(InvalidLayoutError):
            OutputChannel(1, ())

    def test_output_channel_rejects_duplicate_speaker(self) -> None:
        speaker = _speaker_id()

        with pytest.raises(InvalidLayoutError):
            OutputChannel(1, (speaker, speaker))

    def test_zone_lists_speakers_through_its_channels(self) -> None:
        a, b, c = _speaker_id(), _speaker_id(), _speaker_id()
        zone = SpeakerZone(
            ZoneId(uuid.uuid4()), "front", (OutputChannel(1, (a,)), OutputChannel(2, (b, c)))
        )

        assert zone.speaker_ids == (a, b, c)

    def test_zone_needs_a_channel(self) -> None:
        with pytest.raises(InvalidLayoutError):
            SpeakerZone(ZoneId(uuid.uuid4()), "empty", ())

    def test_zone_rejects_repeated_output_number(self) -> None:
        with pytest.raises(InvalidLayoutError):
            SpeakerZone(
                ZoneId(uuid.uuid4()),
                "z",
                (OutputChannel(1, (_speaker_id(),)), OutputChannel(1, (_speaker_id(),))),
            )

    def test_channel_map_lookup_and_replace(self) -> None:
        lobe_a = LobeId(uuid.uuid4())
        lobe_b = LobeId(uuid.uuid4())
        channel_map = ChannelMap((LobeInput(lobe_a, 1),))

        updated = channel_map.with_lobe_input(lobe_a, 5).with_lobe_input(lobe_b, 2)

        assert channel_map.input_for(lobe_a) == 1
        assert updated.input_for(lobe_a) == 5
        assert updated.input_for(lobe_b) == 2
        assert ChannelMap().input_for(lobe_a) is None

    def test_channel_map_rejects_lobe_listed_twice(self) -> None:
        lobe = LobeId(uuid.uuid4())

        with pytest.raises(InvalidLayoutError):
            ChannelMap((LobeInput(lobe, 1), LobeInput(lobe, 2)))

    def test_lobe_input_number_starts_at_one(self) -> None:
        with pytest.raises(InvalidLayoutError):
            LobeInput(LobeId(uuid.uuid4()), 0)
