"""Virtual room: impulse responses and the four matrices D, M, S, H (task 2.4, ADR-0007)."""

import dataclasses
import math
import uuid

import numpy as np
import pytest
from room_fixtures import m, p, valid_room

from clarivo.adapters.sim.directivity import CARDIOID, OMNI, GaussianBeam
from clarivo.adapters.sim.errors import InvalidSimulationParameterError, UnsupportedRoomError
from clarivo.adapters.sim.virtual_room import (
    SPEED_OF_SOUND_M_S,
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
from clarivo.domain.people import TalkerPosition, TalkerPositionId
from clarivo.domain.plan import Polygon2D
from clarivo.domain.room import Room
from clarivo.dsp.bands import octave_bands
from clarivo.dsp.decay import decay_time_s, schroeder_decay_db
from clarivo.dsp.filterbank import apply_band_filter, design_band_filter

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

    def test_amplitude_is_one_over_distance_re_1_m(self) -> None:
        ir = _render(Receiver(NEAR, _toward(NEAR, SOURCE), OMNI))
        level_db = 20 * math.log10(abs(ir[700]) * WHOLE_SAMPLE_DISTANCE_M)
        # 0.1 dB: the octave filter bank sums to unity within 0.5 % (pyroomacoustics design).
        assert level_db == pytest.approx(0.0, abs=0.1)

    def test_lobe_on_axis_and_at_half_width(self) -> None:
        beam = GaussianBeam(width_deg=60.0, floor_db=-20.0)
        on_axis = _render(Receiver(NEAR, _toward(NEAR, SOURCE), beam))[700]
        axis = SOURCE - NEAR
        tilted = np.array([axis[0] * math.cos(math.radians(30)), math.sin(math.radians(30)) * 5, 0])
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


# Classroom-like boxes and absorption. A flat room with alpha 0.35 measures 7-12 % above Eyring
# over seeds and positions (task 2.4 decision doc, V9): the field is not diffuse enough there
# for Eyring's assumption, so that case is recorded for Hiển, not tested with a wider tolerance.
@pytest.mark.parametrize(
    "box", [BoxRoom(5.0, 4.0, 3.0), BoxRoom(8.0, 6.0, 3.0), BoxRoom(12.0, 9.0, 4.0)]
)
@pytest.mark.parametrize("alpha", [0.15, 0.25])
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
