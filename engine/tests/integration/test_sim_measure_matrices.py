"""H, R, S, D and M measured on the simulated classroom match the virtual room (task 2.6).

Phase file, task 2.6: the measured matrices must agree with the virtual room's true paths:
one-third-octave levels within 0.5 dB and band-limited IRs correlated above 0.999, D and M
after normalisation by R compared in 125 Hz-8 kHz. The classroom is 12 x 9 x 3.2 m with two
MXA920 (six lobes each) and eight loudspeakers in four zones; a talker stands at the front.
"""

import dataclasses
import datetime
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
from clarivo.application.errors import EmergencyStopActiveError, MeasurementQualityError
from clarivo.application.feedback_paths import (
    H_REPEATS,
    REPEATABILITY_BANDS,
    FeedbackPaths,
    MeasureFeedbackPaths,
)
from clarivo.application.point_measurement import MeasureAtPoint, PointMeasurement
from clarivo.application.safety import (
    MAX_TALKER_LEVEL_DBA_AT_1M,
    SILENCE_FLOOR_DBFS,
    OutputPath,
    SafetyGuard,
)
from clarivo.application.sweep_measurement import SweepSettings
from clarivo.application.talker_reference import (
    FIRST_TALKER_LEVEL_DBFS,
    NORMALISATION,
    TARGET_TALKER_LEVEL_DBA_AT_1M,
    CalibrateTalkerSimulator,
    TalkerReference,
    normalise_talker_path,
)
from clarivo.domain.calibration import MicCalibration
from clarivo.domain.errors import CalibrationMismatchError
from clarivo.domain.geometry import Angle
from clarivo.domain.heights import STANDING_MOUTH_HEIGHT
from clarivo.domain.people import TalkerPosition, TalkerPositionId
from clarivo.domain.plan import Point2D
from clarivo.domain.room import Room
from clarivo.dsp.bands import Band, band_levels_db, third_octave_bands
from clarivo.dsp.reference import normalise_by_reference, sweep_leq_db, window_direct_sound
from clarivo.dsp.weighting import a_weighting_db
from clarivo.dsp.windowing import LinearIr
from clarivo.model.constants import SPEED_OF_SOUND_M_S
from clarivo.ports.cancellation import CancelToken, Progress, no_progress
from clarivo.ports.dsp_controller import LevelPoint, LevelRole, RouteTarget
from clarivo.ports.errors import InvalidPortValueError, MeasurementNotFoundError
from clarivo.ports.measurement_store import CalibrationId, MeasurementKind, MeasurementRecord
from clarivo.ports.placement import MicAtSeat, MicAtTalkerReference, TalkerAt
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
# IR kept for R, S, D and M: above 2 x RT60 of the classroom (H measures 0.57 s).
IR_LENGTH_S = 1.2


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


# The simulated talker simulator gives exactly 1 FS/FS at 1 m (virtual room convention), so a
# calibration that reads 0 dBFS at this SPL makes the sweep at 0 dBFS peak about 100 dBA at 1 m.
DBSPL_AT_FULL_SCALE = 106.0
CALIBRATION = MicCalibration(
    mic_id="M23 sim",
    calibrator_level_dbspl=94.0,
    reading_dbfs=94.0 - DBSPL_AT_FULL_SCALE,
    preamp_gain_db=0.0,
    calibrated_on=datetime.date(2026, 12, 11),
)
CALIBRATION_ID = CalibrationId("m23-sim-2026-12-11")
# Speed of sound of the virtual room and the reference distance.
ONE_METRE_S = 1.0 / SPEED_OF_SOUND_M_S


@functools.cache
def _calibrated() -> tuple[TalkerReference, SimRig, Room]:
    room = _room()
    sim = sim_rig(room, _config())
    reference = CalibrateTalkerSimulator(sim.rig, ir_length_s=IR_LENGTH_S).run(
        room,
        TALKER_ID,
        mic_calibration=CALIBRATION,
        calibration_id=CALIBRATION_ID,
        cancel=CancelToken(),
        progress=no_progress,
    )
    return reference, sim, room


def _true_sensitivity_dba(sim: SimRig, reference: TalkerReference) -> float:
    """The virtual room's own R, cut with the same window, through the same calibration."""
    paths = sim.bench.paths.reference_from_talker
    true_r = paths.samples[paths.row_ids.index(TALKER_ID), paths.column_ids.index(TALKER_ID)]
    windowed = window_direct_sound(
        true_r,
        fs_hz=FS_HZ,
        time_zero_sample=0,
        arrival_s=ONE_METRE_S,
        length_after_arrival_s=reference.window_s,
    )
    sweep = SweepSettings.for_talker(FS_HZ, -30.0).sweep
    return sweep_leq_db(windowed, sweep, a_weighting_db) + DBSPL_AT_FULL_SCALE


class TestTalkerReference:
    def test_the_sensitivity_is_the_free_field_level_at_1_m(self) -> None:

        reference, sim, _ = _calibrated()
        assert reference.sensitivity_dba_at_1m is not None
        # The measurement sees 50 Hz-16 kHz only (two-channel regularisation): on an ideal
        # impulse that and the window cost 0.04 dB A-weighted (computed on the task 2.6 branch).
        assert reference.sensitivity_dba_at_1m == pytest.approx(
            _true_sensitivity_dba(sim, reference), abs=0.1
        )
        # The room's 1 m direct sound is not exactly an ideal impulse (air absorption, the
        # fractional-delay interpolator): about 0.1 dB under 100 dBA.
        assert reference.sensitivity_dba_at_1m == pytest.approx(100.0, abs=0.5)

    def test_r_is_measured_at_75_dba_and_the_ceiling_is_tightened(self) -> None:
        reference, sim, _ = _calibrated()
        sensitivity = reference.sensitivity_dba_at_1m
        assert sensitivity is not None

        # 75 dBA is under the default -20 dBFS ceiling for this sensitivity.
        assert reference.level_dbfs == pytest.approx(TARGET_TALKER_LEVEL_DBA_AT_1M - sensitivity)
        assert reference.level_dba_at_1m == pytest.approx(TARGET_TALKER_LEVEL_DBA_AT_1M)
        assert sim.guard.ceilings.ceiling_dbfs(OutputPath.TALKER_SIMULATOR) == pytest.approx(
            min(-20.0, MAX_TALKER_LEVEL_DBA_AT_1M - sensitivity)
        )

    def test_the_window_ends_before_the_wall_behind_the_talker(self) -> None:
        reference, _, _ = _calibrated()

        # Mouth at y = 0.8 m, its wall image at y = -0.8 m, the M23 at y = 1.8 m: 2.6 m of
        # reflected path, 1.6 m more than the direct sound.
        assert reference.window_s == pytest.approx(1.6 / SPEED_OF_SOUND_M_S - 0.5e-3)
        assert not reference.reflection_in_window
        # The simulator has no device latency: the direct sound arrives after 1 m.
        assert reference.arrival_s == pytest.approx(ONE_METRE_S, abs=1.0 / FS_HZ)

    def test_r_is_stored_with_its_level_gain_and_calibration(self) -> None:
        reference, sim, room = _calibrated()

        record = sim.store.get(reference.measurement_id)
        assert record.kind is MeasurementKind.TALKER_REFERENCE
        assert record.stimulus_level_dbfs == reference.level_dbfs
        assert record.meas_in_gain_db == 0.0
        assert record.calibration_id == CALIBRATION_ID
        assert len(sim.store.list_records(room.id)) == 1
        assert sim.operator.placements == [TalkerAt(TALKER_ID), MicAtTalkerReference(TALKER_ID)]

    def test_without_a_calibration_r_is_the_safe_first_sweep(self) -> None:
        room = _room()
        sim = sim_rig(room, _config())

        reference = CalibrateTalkerSimulator(sim.rig, ir_length_s=IR_LENGTH_S).run(
            room,
            TALKER_ID,
            mic_calibration=None,
            calibration_id=None,
            cancel=CancelToken(),
            progress=no_progress,
        )

        assert reference.level_dbfs == FIRST_TALKER_LEVEL_DBFS
        assert reference.sensitivity_dba_at_1m is None
        assert reference.level_dba_at_1m is None
        assert sim.guard.ceilings == SafetyGuard().ceilings

    def test_a_calibration_at_another_gain_is_refused_before_any_sound(self) -> None:
        room = _room()
        sim = sim_rig(room, _config())
        other_gain = dataclasses.replace(CALIBRATION, preamp_gain_db=30.0)

        with pytest.raises(CalibrationMismatchError):
            CalibrateTalkerSimulator(sim.rig, ir_length_s=IR_LENGTH_S).run(
                room,
                TALKER_ID,
                mic_calibration=other_gain,
                calibration_id=CALIBRATION_ID,
                cancel=CancelToken(),
                progress=no_progress,
            )
        assert sim.operator.placements == []
        assert sim.bench.dsp.route.target is RouteTarget.NONE

    def test_a_silent_talker_simulator_is_reported(self) -> None:
        room = _room()
        sim = sim_rig(room, _config())
        sim.bench.dsp.set_mute(LevelPoint(LevelRole.TALKER_OUTPUT), 1, muted=True)

        with pytest.raises(MeasurementQualityError):
            CalibrateTalkerSimulator(sim.rig, ir_length_s=IR_LENGTH_S).run(
                room,
                TALKER_ID,
                mic_calibration=None,
                calibration_id=None,
                cancel=CancelToken(),
                progress=no_progress,
            )
        assert sim.store.list_records(room.id) == ()


# Above about 1 kHz the windowed R holds the talker simulator's whole direct sound, so D̂ there
# is the ideal one (see TestPointMeasurement.test_above_1_khz_...).
IDEAL_BANDS = third_octave_bands(1_000.0, 6_300.0)
POINT_IR_LENGTH_S = IR_LENGTH_S
POINT_SEAT_INDEX = 1  # R1C2


@functools.cache
def _measured_point() -> tuple[PointMeasurement, TalkerReference, SimRig, Room]:
    reference, sim, room = _calibrated()
    mic = MicAtSeat(room.seats[POINT_SEAT_INDEX].id)
    result = MeasureAtPoint(sim.rig, ir_length_s=POINT_IR_LENGTH_S).run(
        room, mic, talker=reference, cancel=CancelToken(), progress=no_progress
    )
    return result, reference, sim, room


def _compare_in(
    measured: NDArray[np.float64],
    true: NDArray[np.float64],
    bands: tuple[Band, ...],
    band_hz: tuple[float, float],
) -> tuple[float, float]:
    n = min(measured.size, true.size)
    a, b = measured[:n], true[:n]
    freqs = np.fft.rfftfreq(n, d=1.0 / FS_HZ)
    levels = band_levels_db(np.stack([np.fft.rfft(a), np.fft.rfft(b)], axis=1), freqs, bands)
    sos = scipy.signal.butter(4, band_hz, btype="bandpass", fs=FS_HZ, output="sos")
    fa, fb = scipy.signal.sosfiltfilt(sos, a), scipy.signal.sosfiltfilt(sos, b)
    correlation = float(np.dot(fa, fb) / np.sqrt(np.dot(fa, fa) * np.dot(fb, fb)))
    return float(np.max(np.abs(levels[:, 0] - levels[:, 1]))), correlation


def _true_normalised(
    sim: SimRig, reference: TalkerReference, true_paths: NDArray[np.float64]
) -> NDArray[np.float64]:
    """The virtual room's own paths divided by its own R, cut with the same window (L15).

    The simulator renders every arrival, the direct sound included, through a 512-point octave
    filter bank: its direct sound spreads over +-5.3 ms, longer than R's 4.2 ms window. Dividing
    by the windowed R therefore differs from the ideal below about 1 kHz (up to 0.9 dB at
    316 Hz), on the true paths as on the measured ones; the measurement is checked against the
    true paths under the same definition.
    """
    paths = sim.bench.paths.reference_from_talker
    true_r = paths.samples[paths.row_ids.index(TALKER_ID), paths.column_ids.index(TALKER_ID)]
    n = true_paths.shape[-1]
    windowed = window_direct_sound(
        true_r[:n],
        fs_hz=FS_HZ,
        time_zero_sample=0,
        arrival_s=reference.arrival_s,
        length_after_arrival_s=reference.window_s,
    )
    normalised = normalise_by_reference(
        LinearIr(np.atleast_2d(true_paths).T, 0, FS_HZ),
        LinearIr(windowed[:, np.newaxis], 0, FS_HZ),
        keep_delay_s=ONE_METRE_S,
        gain_correction_db=0.0,
        regularisation=NORMALISATION,
    )
    samples: NDArray[np.float64] = normalised.samples
    return samples


class TestPointMeasurement:
    def test_s_matches_the_virtual_room(self) -> None:
        result, _, sim, room = _measured_point()
        true = sim.bench.paths.s
        row = true.row_ids.index(room.seats[POINT_SEAT_INDEX].id)
        s = _causal(result.s)
        for k, zone_id in enumerate(result.zone_ids):
            assert true.column_ids[k] == zone_id
            level, correlation = _compare(s[:, k], true.samples[row, k])
            assert level <= LEVEL_TOLERANCE_DB
            assert correlation > MIN_CORRELATION

    def test_d_normalised_by_r_matches_the_virtual_room(self) -> None:
        result, reference, sim, room = _measured_point()
        d_record = _one(sim, room, MeasurementKind.TALKER_TO_SEAT)
        true = sim.bench.paths.d
        row = true.row_ids.index(room.seats[POINT_SEAT_INDEX].id)

        d_hat = _causal(normalise_talker_path(d_record, reference))[:, 0]

        expected = _true_normalised(sim, reference, true.samples[row, 0])[:, 0]
        level, correlation = _compare_in(d_hat, expected, REPEATABILITY_BANDS, COMPARISON_BAND_HZ)
        assert level <= LEVEL_TOLERANCE_DB
        assert correlation > MIN_CORRELATION
        assert result.d is not None
        assert np.array_equal(result.d.samples, d_record.ir.samples)

    def test_above_1_khz_d_normalised_by_r_is_the_ideal_one(self) -> None:
        # Decision L15 expected R to be only a smoothed version below about 250 Hz; on the
        # simulator, whose direct sound lasts +-5.3 ms, the effect reaches about 1 kHz.
        _, reference, sim, room = _measured_point()
        d_record = _one(sim, room, MeasurementKind.TALKER_TO_SEAT)
        true = sim.bench.paths.d
        row = true.row_ids.index(room.seats[POINT_SEAT_INDEX].id)

        d_hat = _causal(normalise_talker_path(d_record, reference))[:, 0]

        level, _ = _compare_in(
            d_hat,
            true.samples[row, 0],
            IDEAL_BANDS,
            (IDEAL_BANDS[0].lower_hz, IDEAL_BANDS[-1].upper_hz),
        )
        assert level <= LEVEL_TOLERANCE_DB

    def test_m_normalised_by_r_matches_the_virtual_room(self) -> None:
        result, reference, sim, room = _measured_point()
        m_record = _one(sim, room, MeasurementKind.TALKER_TO_LOBE)
        true = sim.bench.paths.m

        m_hat = _causal(normalise_talker_path(m_record, reference))

        for column, lobe_id in enumerate(result.lobe_ids):
            expected = _true_normalised(
                sim, reference, true.samples[true.row_ids.index(lobe_id), 0]
            )
            level, correlation = _compare_in(
                m_hat[:, column], expected[:, 0], REPEATABILITY_BANDS, COMPARISON_BAND_HZ
            )
            assert level <= LEVEL_TOLERANCE_DB
            assert correlation > MIN_CORRELATION

    def test_the_records_name_their_reference_and_gains(self) -> None:
        result, reference, sim, room = _measured_point()

        s_records = sim.store.list_records(room.id, MeasurementKind.ZONE_TO_SEAT)
        d_record = _one(sim, room, MeasurementKind.TALKER_TO_SEAT)
        m_record = _one(sim, room, MeasurementKind.TALKER_TO_LOBE)
        assert len(s_records) == len(room.zones)
        assert all(r.meas_in_gain_db == result.meas_in_gain_db for r in s_records)
        assert d_record.talker_reference_id == reference.measurement_id
        assert m_record.talker_reference_id == reference.measurement_id
        assert d_record.meas_in_gain_db == result.meas_in_gain_db
        assert m_record.meas_in_gain_db is None
        assert d_record.stimulus_level_dbfs == reference.level_dbfs
        assert set(result.measurement_ids) == {r.id for r in (*s_records, d_record, m_record)}

    def test_without_a_talker_only_s_is_measured(self) -> None:
        room = _room()
        sim = sim_rig(room, _config())
        mic = MicAtSeat(room.seats[0].id)

        result = MeasureAtPoint(sim.rig, ir_length_s=POINT_IR_LENGTH_S).run(
            room, mic, talker=None, cancel=CancelToken(), progress=no_progress
        )

        assert result.d is None
        assert result.m is None
        kinds = {r.kind for r in sim.store.list_records(room.id)}
        assert kinds == {MeasurementKind.ZONE_TO_SEAT}
        assert sim.operator.placements == [mic]

    def test_a_reference_that_is_not_stored_here_is_refused_before_anything_moves(self) -> None:
        reference, _, room = _calibrated()
        other = sim_rig(room, _config())

        with pytest.raises(MeasurementNotFoundError):
            MeasureAtPoint(other.rig, ir_length_s=IR_LENGTH_S).run(
                room,
                MicAtSeat(room.seats[0].id),
                talker=reference,
                cancel=CancelToken(),
                progress=no_progress,
            )
        assert other.operator.placements == []

    def test_a_reference_of_another_level_is_refused(self) -> None:
        reference, sim, room = _calibrated()
        louder = dataclasses.replace(reference, level_dbfs=reference.level_dbfs + 3.0)

        with pytest.raises(InvalidPortValueError):
            MeasureAtPoint(sim.rig, ir_length_s=IR_LENGTH_S).run(
                room,
                MicAtSeat(room.seats[0].id),
                talker=louder,
                cancel=CancelToken(),
                progress=no_progress,
            )


def _one(sim: SimRig, room: Room, kind: MeasurementKind) -> MeasurementRecord:
    (record,) = sim.store.list_records(room.id, kind)
    return record


class _SpyGuard(SafetyGuard):
    """Records the levels applied on the talker path: what was really played."""

    def __init__(self) -> None:
        super().__init__()
        self.talker_levels: list[float] = []

    def record_applied(self, path: OutputPath, level_dbfs: float) -> None:
        # play_guarded records the level when the sweep starts and silence when it ends.
        if path is OutputPath.TALKER_SIMULATOR and level_dbfs > SILENCE_FLOOR_DBFS:
            self.talker_levels.append(level_dbfs)
        super().record_applied(path, level_dbfs)


def _calibration(dbspl_at_full_scale: float) -> MicCalibration:
    return dataclasses.replace(CALIBRATION, reading_dbfs=94.0 - dbspl_at_full_scale)


def _calibrate(
    sim: SimRig,
    room: Room,
    calibration: MicCalibration = CALIBRATION,
    cancel: CancelToken | None = None,
) -> TalkerReference:
    return CalibrateTalkerSimulator(sim.rig, ir_length_s=IR_LENGTH_S).run(
        room,
        TALKER_ID,
        mic_calibration=calibration,
        calibration_id=CALIBRATION_ID,
        cancel=cancel or CancelToken(),
        progress=no_progress,
    )


class TestReviewFixes:
    @pytest.mark.parametrize("loopback_db", [-6.0, 12.0])
    def test_s_does_not_depend_on_the_loopback_gain(self, loopback_db: float) -> None:
        # Review B1 (as task 1.5 Q9): the loopback's own gain is not on the measured path.
        room = _room()
        sim = sim_rig(room, _config())
        sim.bench.dsp.set_level(LevelPoint(LevelRole.LOOPBACK_REFERENCE), 1, loopback_db)
        mic = MicAtSeat(room.seats[POINT_SEAT_INDEX].id)

        result = MeasureAtPoint(sim.rig, ir_length_s=IR_LENGTH_S).run(
            room, mic, talker=None, cancel=CancelToken(), progress=no_progress
        )

        true = sim.bench.paths.s
        row = true.row_ids.index(mic.seat_id)
        s = _causal(result.s)
        for k in range(len(result.zone_ids)):
            level, _ = _compare(s[:, k], true.samples[row, k])
            assert level <= LEVEL_TOLERANCE_DB

    def test_the_sensitivity_does_not_depend_on_the_loopback_gain(self) -> None:
        # Review S9.
        room = _room()
        sim = sim_rig(room, _config())
        sim.bench.dsp.set_level(LevelPoint(LevelRole.LOOPBACK_REFERENCE), 1, 12.0)

        reference = _calibrate(sim, room)

        expected, _, _ = _calibrated()
        assert reference.sensitivity_dba_at_1m == pytest.approx(
            expected.sensitivity_dba_at_1m, abs=0.05
        )

    def test_a_loud_talker_simulator_tightens_the_ceiling_and_r_follows_it(self) -> None:
        # Review B2: about 110 dBA at 1 m per 0 dBFS, so 85 dBA is reached at -25 dBFS, under the
        # default -20 dBFS ceiling. R plays at 75 dBA, -35 dBFS.
        room = _room()
        guard = _SpyGuard()
        sim = sim_rig(room, _config(), guard=guard)

        reference = _calibrate(sim, room, _calibration(116.0))

        sensitivity = reference.sensitivity_dba_at_1m
        assert sensitivity is not None
        assert sensitivity == pytest.approx(110.0, abs=0.5)
        ceiling = guard.ceilings.ceiling_dbfs(OutputPath.TALKER_SIMULATOR)
        assert ceiling == pytest.approx(MAX_TALKER_LEVEL_DBA_AT_1M - sensitivity)
        assert ceiling < -20.0
        assert guard.talker_levels == [
            FIRST_TALKER_LEVEL_DBFS,
            pytest.approx(TARGET_TALKER_LEVEL_DBA_AT_1M - sensitivity),
        ]
        assert (
            sim.store.get(reference.measurement_id).stimulus_level_dbfs == guard.talker_levels[-1]
        )

    def test_a_quiet_talker_simulator_plays_r_at_the_ceiling(self) -> None:
        # About 90 dBA per 0 dBFS: 75 dBA would need -15 dBFS, above the -20 dBFS ceiling, so R
        # plays at -20 dBFS (70 dBA) and says so.
        room = _room()
        guard = _SpyGuard()
        sim = sim_rig(room, _config(), guard=guard)

        reference = _calibrate(sim, room, _calibration(96.0))

        assert reference.level_dbfs == -20.0
        assert guard.talker_levels == [FIRST_TALKER_LEVEL_DBFS, -20.0]
        assert reference.level_dba_at_1m == pytest.approx(70.0, abs=0.5)

    def test_d_and_m_are_played_at_r_s_level(self) -> None:
        # Review S3.
        room = _room()
        guard = _SpyGuard()
        sim = sim_rig(room, _config(), guard=guard)
        reference = _calibrate(sim, room)
        guard.talker_levels.clear()

        MeasureAtPoint(sim.rig, ir_length_s=IR_LENGTH_S).run(
            room,
            MicAtSeat(room.seats[0].id),
            talker=reference,
            cancel=CancelToken(),
            progress=no_progress,
        )

        assert guard.talker_levels == [reference.level_dbfs]

    def test_an_e_stop_during_the_calibration_stores_nothing_and_keeps_the_ceiling(self) -> None:
        # Review S4: tripped as the second sweep starts, after the sensitivity was applied.
        room = _room()
        sim = sim_rig(room, _config())
        steps: list[Progress] = []

        def trip_on_the_second_sweep(step: Progress) -> None:
            steps.append(step)
            if len(steps) == 2:
                sim.guard.trip("E-STOP pressed during the calibration")

        with pytest.raises(EmergencyStopActiveError):
            CalibrateTalkerSimulator(sim.rig, ir_length_s=IR_LENGTH_S).run(
                room,
                TALKER_ID,
                mic_calibration=_calibration(116.0),
                calibration_id=CALIBRATION_ID,
                cancel=CancelToken(),
                progress=trip_on_the_second_sweep,
            )
        assert sim.store.list_records(room.id) == ()
        # About 110 dBA per 0 dBFS: the tightened ceiling (about -25 dBFS) stays after the trip.
        assert sim.guard.ceilings.ceiling_dbfs(OutputPath.TALKER_SIMULATOR) < -20.0
        assert sim.bench.dsp.is_muted(LevelPoint(LevelRole.MASTER), 1)
        assert sim.bench.dsp.is_muted(LevelPoint(LevelRole.MEASUREMENT_MASTER), 1)

    def test_an_e_stop_during_the_talker_sweep_at_a_point_stores_nothing(self) -> None:
        room = _room()
        sim = sim_rig(room, _config())
        reference = _calibrate(sim, room)
        before = sim.store.list_records(room.id)
        n_zones = len(room.zones)
        steps: list[Progress] = []

        def trip_on_the_talker_sweep(step: Progress) -> None:
            steps.append(step)
            if len(steps) == n_zones + 1:
                sim.guard.trip("E-STOP pressed during D and M")

        with pytest.raises(EmergencyStopActiveError):
            MeasureAtPoint(sim.rig, ir_length_s=IR_LENGTH_S).run(
                room,
                MicAtSeat(room.seats[0].id),
                talker=reference,
                cancel=CancelToken(),
                progress=trip_on_the_talker_sweep,
            )
        assert sim.store.list_records(room.id) == before
        assert sim.bench.dsp.is_muted(LevelPoint(LevelRole.MASTER), 1)
        assert sim.bench.dsp.is_muted(LevelPoint(LevelRole.MEASUREMENT_MASTER), 1)
