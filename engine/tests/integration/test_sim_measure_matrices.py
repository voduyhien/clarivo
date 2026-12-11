"""H, R, S, D and M measured on the simulated classroom match the virtual room (task 2.6).

Phase file, task 2.6: the measured matrices must agree with the virtual room's true paths:
one-third-octave levels within 0.5 dB and band-limited IRs correlated above 0.999, D and M
after normalisation by R compared in 125 Hz-8 kHz. The classroom is 12 x 9 x 3.2 m with two
MXA920 (six lobes each) and eight loudspeakers in four zones; a talker stands at the front.
"""

import dataclasses
import functools
import uuid

import numpy as np
import pytest
import scipy.signal
from numpy.typing import NDArray

from clarivo.adapters.sim.virtual_room import (
    OctaveAbsorption,
    SurfaceAbsorption,
    VirtualRoomConfig,
)
from clarivo.application.errors import EmergencyStopActiveError
from clarivo.application.feedback_paths import (
    H_REPEATS,
    REPEATABILITY_BANDS,
    FeedbackPaths,
    MeasureFeedbackPaths,
)
from clarivo.domain.geometry import Angle
from clarivo.domain.heights import STANDING_MOUTH_HEIGHT
from clarivo.domain.people import TalkerPosition, TalkerPositionId
from clarivo.domain.plan import Point2D
from clarivo.domain.room import Room
from clarivo.dsp.bands import band_levels_db
from clarivo.dsp.windowing import LinearIr
from clarivo.ports.cancellation import CancelToken, Progress, no_progress
from clarivo.ports.dsp_controller import LevelPoint, LevelRole
from clarivo.ports.measurement_store import MeasurementKind
from classroom_fixture import classroom
from sim_rig import SimRig, sim_rig

pytestmark = pytest.mark.slow

FS_HZ = 48_000.0
# Sabine RT60 of the classroom with alpha = 0.3 everywhere: 0.161 V / (S alpha) = 0.53 s; the
# simulated IRs run past 2 x RT60 so the measured window (2 x T30) is not cut by the simulator.
SIM_IR_LENGTH_S = 1.5
# Phase file, task 2.6.
LEVEL_TOLERANCE_DB = 0.5
MIN_CORRELATION = 0.999
COMPARISON_BAND_HZ = (125.0, 8_000.0)
TALKER_ID = TalkerPositionId(uuid.UUID(int=900))


def _config() -> VirtualRoomConfig:
    return VirtualRoomConfig(
        fs_hz=FS_HZ,
        absorption=SurfaceAbsorption.uniform(OctaveAbsorption.uniform(0.3)),
        ir_length_s=SIM_IR_LENGTH_S,
        seed=4,
    )


def _room() -> Room:
    """The classroom with a standing talker at the front, facing the class."""
    talker = TalkerPosition(
        TALKER_ID,
        Point2D.from_m(6.0, 0.8),
        Angle.from_deg(90.0),
        STANDING_MOUTH_HEIGHT,
        name="teacher",
    )
    return dataclasses.replace(classroom(), talker_positions=(talker,))


@functools.cache
def _measured_h() -> tuple[FeedbackPaths, SimRig, Room]:
    room = _room()
    sim = sim_rig(room, _config())
    result = MeasureFeedbackPaths(sim.rig).run(room, cancel=CancelToken(), progress=no_progress)
    return result, sim, room


def _band_limited(ir: NDArray[np.float64]) -> NDArray[np.float64]:
    sos = scipy.signal.butter(4, COMPARISON_BAND_HZ, btype="bandpass", fs=FS_HZ, output="sos")
    filtered: NDArray[np.float64] = scipy.signal.sosfiltfilt(sos, ir)
    return filtered


def _compare(measured: NDArray[np.float64], true: NDArray[np.float64]) -> tuple[float, float]:
    """Largest one-third-octave level difference (dB) and band-limited correlation."""
    n = min(measured.size, true.size)
    a, b = measured[:n], true[:n]
    freqs = np.fft.rfftfreq(n, d=1.0 / FS_HZ)
    levels = band_levels_db(
        np.stack([np.fft.rfft(a), np.fft.rfft(b)], axis=1), freqs, REPEATABILITY_BANDS
    )
    level_error = float(np.max(np.abs(levels[:, 0] - levels[:, 1])))
    fa, fb = _band_limited(a), _band_limited(b)
    correlation = float(np.dot(fa, fb) / np.sqrt(np.dot(fa, fa) * np.dot(fb, fb)))
    return level_error, correlation


def _causal(ir: LinearIr) -> NDArray[np.float64]:
    causal: NDArray[np.float64] = ir.samples[ir.time_zero_sample :]
    return causal


class TestFeedbackPaths:
    def test_every_path_matches_the_virtual_room(self) -> None:
        result, sim, _ = _measured_h()
        true = sim.bench.paths.h
        worst_level, worst_correlation = 0.0, 1.0
        for k, zone_id in enumerate(result.zone_ids):
            measured = _causal(result.ir[zone_id])
            for column, lobe_id in enumerate(result.lobe_ids):
                row = true.row_ids.index(lobe_id)
                assert true.column_ids[k] == zone_id
                level, correlation = _compare(measured[:, column], true.samples[row, k])
                worst_level = max(worst_level, level)
                worst_correlation = min(worst_correlation, correlation)
        assert worst_level <= LEVEL_TOLERANCE_DB
        assert worst_correlation > MIN_CORRELATION

    def test_the_window_holds_twice_the_rt60(self) -> None:
        result, _, _ = _measured_h()

        assert result.rt60_s is not None
        # Sabine gives 0.53 s; the image-source room with scattering is within about 20 %.
        assert result.rt60_s == pytest.approx(0.53, rel=0.25)
        assert result.ir_length_s == pytest.approx(max(2.0 * result.rt60_s, 1.0))
        n_causal = (
            result.ir[result.zone_ids[0]].samples.shape[0]
            - result.ir[result.zone_ids[0]].time_zero_sample
        )
        assert n_causal == round(result.ir_length_s * FS_HZ)

    def test_the_repeats_are_stored_and_agree(self) -> None:
        result, sim, room = _measured_h()

        records = sim.store.list_records(room.id, MeasurementKind.ZONE_TO_LOBE)
        assert {r.id for r in records} == set(result.measurement_ids)
        assert len(records) == H_REPEATS * len(room.zones)
        assert sorted(r.repeat_index for r in records) == sorted(
            list(range(H_REPEATS)) * len(room.zones)
        )
        # The simulator only adds its noise floor (-70 dBFS) between runs.
        assert result.unsteady_paths == ()
        assert max(r.delay_spread_s for r in result.repeatability.values()) < 1.0 / FS_HZ

    def test_the_bench_is_left_safe(self) -> None:
        _, sim, _ = _measured_h()
        dsp = sim.bench.dsp
        meas_mute = LevelPoint(LevelRole.MEASUREMENT_MUTE)
        assert all(
            dsp.is_muted(meas_mute, ch)
            for ch in range(1, dsp.measurement_mute_layout.n_channels + 1)
        )
        assert dsp.is_muted(LevelPoint(LevelRole.MEASUREMENT_MASTER), 1)
        assert all(not array.measurement_mode for array in sim.bench.mic_arrays.values())

    def test_an_e_stop_during_h_stores_nothing(self) -> None:
        room = _room()
        sim = sim_rig(room, _config())
        steps: list[Progress] = []

        def trip_on_the_third_sweep(step: Progress) -> None:
            steps.append(step)
            if len(steps) == 3:
                sim.guard.trip("E-STOP pressed during H")

        with pytest.raises(EmergencyStopActiveError):
            MeasureFeedbackPaths(sim.rig).run(
                room, cancel=CancelToken(), progress=trip_on_the_third_sweep
            )
        assert sim.store.list_records(room.id) == ()
        assert sim.bench.dsp.is_muted(LevelPoint(LevelRole.MASTER), 1)
        assert sim.bench.dsp.is_muted(LevelPoint(LevelRole.MEASUREMENT_MASTER), 1)
