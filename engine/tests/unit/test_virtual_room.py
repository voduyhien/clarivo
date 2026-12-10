"""Virtual room: impulse responses and the four matrices D, M, S, H (task 2.4, ADR-0007)."""

import dataclasses
import math
import uuid

import numpy as np
import pytest

from clarivo.adapters.sim.constants import SPEED_OF_SOUND_M_S
from clarivo.adapters.sim.directivity import CARDIOID, OMNI, GaussianBeam
from clarivo.adapters.sim.errors import InvalidSimulationParameterError, UnsupportedRoomError
from clarivo.adapters.sim.virtual_room import (
    BoxRoom,
    Emitter,
    OctaveAbsorption,
    Receiver,
    SurfaceAbsorption,
    VirtualRoom,
    VirtualRoomConfig,
    box_of,
    render_impulse_response,
)
from clarivo.domain.geometry import Angle, Direction3D, Point3D
from clarivo.domain.people import (
    MeasurementPoint,
    MeasurementPointId,
    TalkerPosition,
    TalkerPositionId,
)
from clarivo.domain.plan import Polygon2D
from clarivo.domain.room import Room
from clarivo.dsp.bands import octave_bands
from clarivo.dsp.decay import decay_time_s, schroeder_decay_db
from clarivo.dsp.filterbank import apply_band_filter, design_band_filter
from room_fixtures import m, p, valid_room

FS_HZ = 48_000.0
# A delay of exactly 700 samples: the direct sound lands on a sample, so its peak is its amplitude.
WHOLE_SAMPLE_DISTANCE_M = 700 * SPEED_OF_SOUND_M_S / FS_HZ


def _config(
    alpha: float = 0.3, ir_length_s: float = 0.1, *, air: bool = False
) -> VirtualRoomConfig:
    return VirtualRoomConfig(
        fs_hz=FS_HZ,
        absorption=SurfaceAbsorption.uniform(OctaveAbsorption.uniform(alpha)),
        ir_length_s=ir_length_s,
        air_absorption=air,
    )


def _toward(a: np.ndarray, b: np.ndarray) -> Direction3D:
    d = b - a
    return Direction3D.from_components(float(d[0]), float(d[1]), float(d[2]))


BOX = BoxRoom(width_m=12.0, depth_m=10.0, height_m=4.0)
SOURCE = np.array([3.0, 5.0, 2.0])
NEAR = SOURCE + np.array([WHOLE_SAMPLE_DISTANCE_M, 0.0, 0.0])


def _render(receiver: Receiver, emitter: Emitter | None = None, alpha: float = 0.9) -> np.ndarray:
    emitter = emitter or Emitter(SOURCE, _toward(SOURCE, NEAR), OMNI)
    return render_impulse_response(BOX, emitter, receiver, _config(alpha))


class TestDirectSound:
    def test_arrives_after_distance_over_c(self) -> None:
        for distance_m in (1.37, 2.9, 5.55):
            at = SOURCE + np.array([0.0, 0.0, 0.0]) + np.array([distance_m, 0.0, 0.0])
            ir = _render(Receiver(at, _toward(at, SOURCE), OMNI))
            expected = distance_m / SPEED_OF_SOUND_M_S * FS_HZ
            # The direct sound is the largest arrival here (alpha 0.9); +-1 sample (plan).
            assert abs(int(np.argmax(np.abs(ir))) - expected) <= 1.0

    @pytest.mark.parametrize("delay_samples", [300, 700, 1100])
    def test_amplitude_is_one_over_distance_re_1_m(self, delay_samples: int) -> None:
        # Whole-sample delays: the direct sound lands on a sample, so the sample is its amplitude.
        distance_m = delay_samples * SPEED_OF_SOUND_M_S / FS_HZ
        at = SOURCE + np.array([distance_m, 0.0, 0.0])
        ir = _render(Receiver(at, _toward(at, SOURCE), OMNI))
        level_db = 20 * math.log10(abs(ir[delay_samples]) * distance_m)
        # 0.1 dB: the octave filter bank sums to unity within 0.5 % (pyroomacoustics design).
        assert level_db == pytest.approx(0.0, abs=0.1)

    def test_lobe_on_axis_and_at_half_width(self) -> None:
        beam = GaussianBeam(width_deg=60.0, floor_db=-20.0)
        axis = (SOURCE - NEAR) / np.linalg.norm(SOURCE - NEAR)  # here -x
        half = math.radians(30.0)
        tilted = np.array([axis[0] * math.cos(half), math.sin(half), 0.0])  # axis turned 30°
        on_axis = _render(Receiver(NEAR, _toward(NEAR, SOURCE), beam))[700]
        off = _render(Receiver(NEAR, _toward(np.zeros(3), tilted), beam))[700]
        assert 20 * math.log10(abs(off / on_axis)) == pytest.approx(-6.02, abs=0.1)

    def test_a_cardioid_source_facing_away_sends_no_direct_sound(self) -> None:
        away = Emitter(SOURCE, _toward(NEAR, SOURCE), CARDIOID)
        ir = _render(Receiver(NEAR, _toward(NEAR, SOURCE), OMNI), away)
        assert abs(ir[700]) * WHOLE_SAMPLE_DISTANCE_M < 1e-3


def _eyring_t60_s(box: BoxRoom, alpha: float, air_m_per_m: float) -> float:
    """Eyring with air absorption: T = 24·ln10·V / (c·(-S·ln(1-a) + 4·m·V)) (Kuttruff 2009)."""
    volume = box.width_m * box.depth_m * box.height_m
    area = 2 * (box.width_m * box.depth_m + box.width_m * box.height_m + box.depth_m * box.height_m)
    absorption = -area * math.log(1 - alpha) + 4 * air_m_per_m * volume
    return 24 * math.log(10) * volume / (SPEED_OF_SOUND_M_S * absorption)


# Classroom-like boxes and absorption where Eyring's diffuse-field assumption holds. Large or
# flat rooms with alpha >= 0.25 measure above Eyring: 12 x 9 x 4 m at alpha 0.25 +6.5 to +15 %
# over four seeds, alpha 0.35 up to +17 % (task 2.4 decision doc, V9). Those cases are recorded
# for Hiển, not tested with a wider tolerance.
EYRING_CASES = [
    (BoxRoom(5.0, 4.0, 3.0), 0.15),
    (BoxRoom(5.0, 4.0, 3.0), 0.25),
    (BoxRoom(8.0, 6.0, 3.0), 0.15),
    (BoxRoom(8.0, 6.0, 3.0), 0.25),
    (BoxRoom(12.0, 9.0, 4.0), 0.15),
]


@pytest.mark.parametrize(("box", "alpha"), EYRING_CASES)
@pytest.mark.parametrize(("center_hz", "air_m_per_m"), [(500.0, 0.0006), (1000.0, 0.001)])
def test_reverberation_time_matches_eyring(
    box: BoxRoom, alpha: float, center_hz: float, air_m_per_m: float
) -> None:
    # Air: energy attenuation per metre at 20 °C, 30-50 % RH (the table the room uses).
    expected_s = _eyring_t60_s(box, alpha, air_m_per_m)
    # The IR must reach -35 dB of the decay (0.58 T) with room to spare.
    config = _config(alpha, ir_length_s=0.8 * expected_s, air=True)
    source = np.array([1.3, 1.1, 1.4])
    at = np.array([box.width_m - 1.7, box.depth_m - 1.2, 1.2])
    ir = render_impulse_response(
        box,
        Emitter(source, _toward(source, at), OMNI),
        Receiver(at, _toward(at, source), OMNI),
        config,
    )
    band = octave_bands(0.9 * center_hz, 1.1 * center_hz)[0]
    filtered = apply_band_filter(ir, design_band_filter(band, fs_hz=FS_HZ), time_reversed=True)
    onset = int(np.argmax(np.abs(filtered)))
    edc = schroeder_decay_db(
        filtered[onset:], truncation_samples=filtered.size - onset, tail_energy=0.0
    )
    t30_s = decay_time_s(edc, fs_hz=FS_HZ, start_db=-5.0, end_db=-35.0)
    # +-10 %: twice the 5 % just-noticeable difference of reverberation time (ISO 3382-1);
    # measured -3 % to +8 % on this grid (task 2.4 decision doc).
    assert t30_s == pytest.approx(expected_s, rel=0.10)


def _t30_against_eyring(box: BoxRoom, alpha: float, scattering: float) -> tuple[float, float]:
    expected_s = _eyring_t60_s(box, alpha, 0.0006)
    config = dataclasses.replace(
        _config(alpha, ir_length_s=0.8 * expected_s, air=True), scattering=scattering
    )
    source = np.array([1.3, 1.1, 1.4])
    at = np.array([box.width_m - 1.7, box.depth_m - 1.2, 1.2])
    ir = render_impulse_response(
        box,
        Emitter(source, _toward(source, at), OMNI),
        Receiver(at, _toward(at, source), OMNI),
        config,
    )
    band = octave_bands(450.0, 560.0)[0]
    filtered = apply_band_filter(ir, design_band_filter(band, fs_hz=FS_HZ), time_reversed=True)
    onset = int(np.argmax(np.abs(filtered)))
    edc = schroeder_decay_db(
        filtered[onset:], truncation_samples=filtered.size - onset, tail_energy=0.0
    )
    return decay_time_s(edc, fs_hz=FS_HZ, start_db=-5.0, end_db=-35.0), expected_s


LARGE_FLAT = BoxRoom(12.0, 9.0, 4.0)


def test_large_flat_absorbing_room_decays_slower_than_eyring_at_default_scattering() -> None:
    # Not diffuse at scattering 0.3: +6.5 to +15 % above Eyring over four seeds (decision doc,
    # V9). The bounds hold the documented behaviour with room for the seed's spread.
    t30_s, expected_s = _t30_against_eyring(LARGE_FLAT, 0.25, 0.3)
    assert 1.03 < t30_s / expected_s < 1.25


def test_more_scattering_brings_the_large_flat_room_back_to_eyring() -> None:
    # The evidence that the gap above is the field, not the code: at scattering 0.7 the same
    # room measures +4 to +6 % (task 2.4 review), and four times more rays changed nothing.
    t30_s, expected_s = _t30_against_eyring(LARGE_FLAT, 0.25, 0.7)
    assert t30_s == pytest.approx(expected_s, rel=0.10)


def _room_with_talker() -> tuple[Room, TalkerPosition]:
    room = valid_room()
    talker = TalkerPosition(TalkerPositionId(uuid.uuid4()), p(4.0, 1.0), Angle.from_deg(90))
    return dataclasses.replace(room, talker_positions=(talker,)), talker


class TestVirtualRoom:
    def test_four_matrices_follow_the_conventions(self) -> None:
        room, talker = _room_with_talker()
        paths = VirtualRoom(room, _config()).paths()
        seats = tuple(s.id for s in room.seats)
        lobes = tuple(lobe.id for _, lobe in room.lobes)
        zones = tuple(z.id for z in room.zones)
        assert (paths.d.row_ids, paths.d.column_ids) == (seats, (talker.id,))
        assert (paths.m.row_ids, paths.m.column_ids) == (lobes, (talker.id,))
        assert (paths.s.row_ids, paths.s.column_ids) == (seats, zones)
        assert (paths.h.row_ids, paths.h.column_ids) == (lobes, zones)
        h = paths.h.transfer_matrix()
        assert h.values.shape == (h.freqs_hz.size, len(lobes), len(zones))
        assert h.freqs_hz[1] == pytest.approx(FS_HZ / paths.h.samples.shape[-1])

    def test_a_zone_is_the_sum_of_its_loudspeakers(self) -> None:
        room, _ = _room_with_talker()
        whole = VirtualRoom(room, _config()).paths().s.samples
        first_zone_speakers = {
            sid for ch in room.zones[0].output_channels for sid in ch.speaker_ids
        }
        only_one = dataclasses.replace(
            room,
            speakers=tuple(s for s in room.speakers if s.id in first_zone_speakers),
            zones=room.zones[:1],
        )
        alone = VirtualRoom(only_one, _config()).paths().s.samples
        assert np.allclose(whole[:, 0, :], alone[:, 0, :])

    def test_output_channels_sum_to_their_zone(self) -> None:
        # S and H by Tesira output channel (line check, CL_SpkLevel_<j>) add up to the zone.
        room, _ = _room_with_talker()
        paths = VirtualRoom(room, _config()).paths()
        outputs = tuple(ch.tesira_output for z in room.zones for ch in z.output_channels)
        assert paths.s_by_output.column_ids == outputs
        assert paths.h_by_output.column_ids == outputs
        assert paths.h_by_output.row_ids == paths.h.row_ids
        for k, zone in enumerate(room.zones):
            cols = [outputs.index(ch.tesira_output) for ch in zone.output_channels]
            for whole, by_output in ((paths.s, paths.s_by_output), (paths.h, paths.h_by_output)):
                summed = by_output.samples[:, cols, :].sum(axis=1)
                assert np.allclose(summed, whole.samples[:, k, :], atol=1e-12)

    def test_measurement_points_hear_talkers_and_outputs(self) -> None:
        room, talker = _room_with_talker()
        point = MeasurementPoint(
            MeasurementPointId(uuid.UUID(int=77)), "P1", room.seats[0].position
        )
        room = dataclasses.replace(room, measurement_points=(point,))
        paths = VirtualRoom(room, _config()).paths()
        assert paths.point_from_talker.row_ids == (point.id,)
        assert paths.point_from_talker.column_ids == (talker.id,)
        assert paths.point_from_output.row_ids == (point.id,)
        assert paths.point_from_output.column_ids == paths.s_by_output.column_ids
        # Same place and height as the seat's ear: the same direct sound.
        seat = np.abs(paths.d.samples[0, 0])
        at_point = np.abs(paths.point_from_talker.samples[0, 0])
        assert int(np.argmax(at_point)) == int(np.argmax(seat))

    def test_the_talker_reference_is_1_m_in_front_on_axis(self) -> None:
        # R (ADR-0010): the direct sound 1 m on axis is the on-axis free field at 1 m, which is
        # how every path is normalised (amplitude 1, delay 1 m / c).
        room, talker = _room_with_talker()
        paths = VirtualRoom(room, _config()).paths()
        reference = paths.reference_from_talker
        assert (reference.row_ids, reference.column_ids) == ((talker.id,), (talker.id,))
        assert paths.reference_from_output.row_ids == (talker.id,)
        assert paths.reference_from_output.column_ids == paths.s_by_output.column_ids
        ir = reference.samples[0, 0]
        direct = round(FS_HZ / SPEED_OF_SOUND_M_S)
        # The direct sound is the strongest arrival; reflections from 1.6 m above the floor and
        # beyond come later and weaker.
        assert int(np.argmax(np.abs(ir))) == pytest.approx(direct, abs=1)
        # A fractional delay spreads the unit impulse over neighbouring samples, so sum their
        # energy over +-3 samples. Measured: 0.990 (0.992 over +-20 samples: the truncated
        # fractional-delay kernel keeps a little less than all of it); 2 % covers that.
        energy = float(np.sum(ir[direct - 3 : direct + 4] ** 2))
        assert energy == pytest.approx(1.0, rel=0.02)

    def test_a_talker_facing_a_wall_within_1_m_has_no_reference(self) -> None:
        # Its D and M are simulated as usual; only R, whose point is outside the room, is not.
        room = valid_room()
        talker = TalkerPosition(TalkerPositionId(uuid.uuid4()), p(4.0, 0.5), Angle.from_deg(-90))
        room = dataclasses.replace(room, talker_positions=(talker,))
        paths = VirtualRoom(room, _config()).paths()
        assert paths.d.column_ids == (talker.id,)
        assert paths.reference_from_talker.row_ids == ()
        assert paths.reference_from_output.row_ids == ()

    def test_a_reference_point_too_close_to_a_wall_is_not_moved_but_left_out(self) -> None:
        # 1 m in front lands 0.05 m from the wall, inside the clearance that would move it.
        room = valid_room()
        talker = TalkerPosition(TalkerPositionId(uuid.uuid4()), p(4.0, 1.05), Angle.from_deg(-90))
        room = dataclasses.replace(room, talker_positions=(talker,))
        assert VirtualRoom(room, _config()).paths().reference_from_talker.row_ids == ()

    def test_adding_measurement_points_leaves_d_m_s_h_unchanged(self) -> None:
        room, _ = _room_with_talker()
        point = MeasurementPoint(
            MeasurementPointId(uuid.UUID(int=78)), "P1", room.seats[0].position
        )
        before = VirtualRoom(room, _config()).paths()
        after = VirtualRoom(
            dataclasses.replace(room, measurement_points=(point,)), _config()
        ).paths()
        for name in ("d", "m", "s", "h"):
            assert np.array_equal(getattr(before, name).samples, getattr(after, name).samples)

    def test_is_deterministic(self) -> None:
        room, _ = _room_with_talker()
        first = VirtualRoom(room, _config()).paths()
        second = VirtualRoom(room, _config()).paths()
        assert np.array_equal(first.h.samples, second.h.samples)
        assert np.array_equal(first.d.samples, second.d.samples)


class TestConfig:
    @pytest.mark.parametrize("coeffs", [(0.3,) * 5, (0.3,) * 5 + (1.0,), (0.3,) * 5 + (math.nan,)])
    def test_absorption_needs_six_coefficients_in_range(self, coeffs: tuple[float, ...]) -> None:
        with pytest.raises(InvalidSimulationParameterError):
            OctaveAbsorption(coeffs)

    @pytest.mark.parametrize(
        "change",
        [
            {"fs_hz": 0.0},
            {"ir_length_s": -1.0},
            {"scattering": 1.5},
            {"n_rays": 0},
            {"ism_max_order": -1},
        ],
    )
    def test_rejects_bad_settings(self, change: dict[str, object]) -> None:
        with pytest.raises(InvalidSimulationParameterError):
            dataclasses.replace(_config(), **change)  # type: ignore[arg-type]


class TestEdgeCases:
    def test_a_room_without_talkers_or_seats_has_empty_d_and_m(self) -> None:
        room = dataclasses.replace(valid_room(), seats=())
        paths = VirtualRoom(room, _config()).paths()
        assert paths.d.samples.shape[:2] == (0, 0)
        assert paths.m.samples.shape[:2] == (len(room.lobes), 0)
        assert paths.h.samples.shape[:2] == (len(room.lobes), len(room.zones))

    def test_a_room_without_seats_or_arrays_gives_empty_matrices(self) -> None:
        room = dataclasses.replace(valid_room(), seats=(), mic_arrays=())
        paths = VirtualRoom(room, _config()).paths()
        assert paths.s.samples.shape[:2] == (0, len(room.zones))
        assert paths.h.samples.shape[:2] == (0, len(room.zones))

    def test_a_lobe_aimed_at_its_own_array_is_refused(self) -> None:
        room = valid_room()
        array = room.mic_arrays[0]
        # Aim point right under the array, at the array's own height.
        lobe = dataclasses.replace(
            array.lobes[0],
            aim_point=p(array.position.x.value_m, array.position.y.value_m),
            aim_height_above_floor=m(array.position.z.value_m - 0.1),
        )
        moved = dataclasses.replace(room, mic_arrays=(dataclasses.replace(array, lobes=(lobe,)),))
        with pytest.raises(UnsupportedRoomError, match="own array"):
            VirtualRoom(moved, _config()).paths()

    def test_seats_and_lobes_get_their_own_late_noise(self) -> None:
        # Review: seat j and lobe j once shared a noise seed, making D and M tails coherent.
        room, _ = _room_with_talker()
        paths = VirtualRoom(room, _config()).paths()
        late = slice(int(0.05 * FS_HZ), None)
        seat, lobe = paths.d.samples[0, 0, late], paths.m.samples[0, 0, late]
        correlation = float(np.corrcoef(seat, lobe)[0, 1])
        assert abs(correlation) < 0.5


class TestBox:
    def test_axis_aligned_rectangle_anywhere(self) -> None:
        room = dataclasses.replace(
            valid_room(), outline=Polygon2D((p(2, 1), p(10, 1), p(10, 7), p(2, 7)))
        )
        box = box_of(room)
        assert (box.width_m, box.depth_m, box.height_m, box.origin_x_m, box.origin_y_m) == (
            8.0,
            6.0,
            3.0,
            2.0,
            1.0,
        )

    def test_rejects_other_outlines(self) -> None:
        room = dataclasses.replace(
            valid_room(), outline=Polygon2D((p(0, 0), p(8, 0), p(8, 6), p(4, 8), p(0, 6)))
        )
        with pytest.raises(UnsupportedRoomError, match="rectangle"):
            box_of(room)

    def test_rejects_devices_outside_the_room(self) -> None:
        room = valid_room()
        outside = dataclasses.replace(room.speakers[0], position=Point3D(m(9.0), m(1.0), m(2.5)))
        moved = dataclasses.replace(room, speakers=(outside, *room.speakers[1:]))
        with pytest.raises(UnsupportedRoomError, match="outside"):
            VirtualRoom(moved, _config()).paths()


def _late_energy(config: VirtualRoomConfig, box: BoxRoom, window_s: float) -> float:
    source = np.array([1.3, 1.1, 1.4])
    at = np.array([box.width_m - 1.7, box.depth_m - 1.2, 1.2])
    ir = render_impulse_response(
        box,
        Emitter(source, _toward(source, at), OMNI),
        Receiver(at, _toward(at, source), OMNI),
        config,
    )
    direct_end = int((np.linalg.norm(at - source) / SPEED_OF_SOUND_M_S + 0.002) * FS_HZ)
    return float(np.sum(ir[direct_end : int(window_s * FS_HZ)] ** 2))


def test_the_split_between_images_and_rays_does_not_count_twice() -> None:
    # Review B2: images to order 3 plus rays must carry the energy of rays alone (order 0),
    # in the early part where they overlap. 5 %: the ray estimate's spread at 20 000 rays.
    box = BoxRoom(8.0, 6.0, 3.0)
    hybrid = _late_energy(_config(0.2, ir_length_s=0.08), box, 0.06)
    rays = _late_energy(
        dataclasses.replace(_config(0.2, ir_length_s=0.08), ism_max_order=0), box, 0.06
    )
    assert hybrid == pytest.approx(rays, rel=0.05)


def test_reflected_energy_matches_barrons_revised_theory() -> None:
    # Review B1: the energy after the direct sound, relative to the 1 m free field of an omni
    # source, is (31200 T / V)·e^(-0.04 r / T) / 100 (M. Barron and L.-J. Lee, "Energy relations
    # in concert auditoriums", JASA 84(2), 1988; their direct sound is 100 / r²), with T the
    # decay the room follows (Eyring). 15 %: the theory assumes a diffuse field, and measured
    # rooms scatter about it by +-1 dB (26 %) in Barron and Lee's data.
    alpha = 0.15
    box = BoxRoom(8.0, 6.0, 3.0)
    volume = 8.0 * 6.0 * 3.0
    distance = float(np.linalg.norm(np.array([6.3, 4.8, 1.2]) - np.array([1.3, 1.1, 1.4])))
    t60 = _eyring_t60_s(box, alpha, 0.0)
    expected = 31_200 * t60 / volume * math.exp(-0.04 * distance / t60) / 100
    energy = _late_energy(_config(alpha, ir_length_s=1.2 * t60), box, 1.2 * t60)
    assert energy == pytest.approx(expected, rel=0.15)
