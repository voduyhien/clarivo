"""Input checks of the task 2.6 PR 3 use cases, refused before anything moves or plays."""

import dataclasses
import datetime
import uuid

import numpy as np
import pytest

from clarivo.adapters.memory_store.measurements import InMemoryMeasurementStore
from clarivo.application.feedback_paths import (
    MAX_RT60_S,
    REPEATABILITY_WARNING_DB,
    FeedbackPaths,
    MeasureFeedbackPaths,
    largest_t30_s,
)
from clarivo.application.measurement_rig import MeasurementRig
from clarivo.application.point_measurement import MeasureAtPoint
from clarivo.application.ramp import RampExecutor
from clarivo.application.safety import SafetyGuard
from clarivo.application.talker_reference import (
    CalibrateTalkerSimulator,
    TalkerReference,
    normalise_talker_path,
    refer_to_reference_gain,
)
from clarivo.domain.calibration import MicCalibration
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.domain.geometry import Angle
from clarivo.domain.people import SeatId, TalkerPosition, TalkerPositionId
from clarivo.domain.plan import Point2D
from clarivo.domain.room import Room, RoomId
from clarivo.dsp.quality import Repeatability
from clarivo.dsp.windowing import LinearIr
from clarivo.ports.audio import DvsLayout
from clarivo.ports.cancellation import CancelToken, no_progress
from clarivo.ports.dsp_controller import LevelPoint, LevelRole
from clarivo.ports.errors import InvalidPortValueError
from clarivo.ports.measurement_store import (
    LobeReceiver,
    MeasurementId,
    MeasurementKind,
    MeasurementRecord,
    TalkerSource,
    ZoneSource,
)
from clarivo.ports.placement import MicAtSeat, MicAtTalkerReference
from dsp_signals import exponential_noise_ir
from port_fakes import FakeAudioIO, FakeClock, FakeDsp
from room_fixtures import valid_room

FS_HZ = 48_000.0
WHEN = datetime.datetime(2026, 12, 11, tzinfo=datetime.UTC)
TALKER = TalkerPositionId(uuid.UUID(int=7))
SEAT = SeatId(uuid.UUID(int=8))
ROOM = RoomId(uuid.UUID(int=9))
ZONE = ZoneId(uuid.UUID(int=10))
LOBE = LobeId(uuid.UUID(int=11))


class _NoOperator:
    def request_placement(self, placement: object, *, cancel: CancelToken) -> None:
        raise AssertionError("must not be asked")


def _rig() -> tuple[MeasurementRig, FakeDsp]:
    guard, dsp = SafetyGuard(), FakeDsp()
    rig = MeasurementRig(
        guard=guard,
        dsp=dsp,
        audio=FakeAudioIO(),
        mic_arrays=(),
        ramp=RampExecutor(guard, FakeClock()),
        operator=_NoOperator(),
        store=InMemoryMeasurementStore(),
        layout=DvsLayout({}),
        extra_latency_s=0.005,
        now=lambda: WHEN,
    )
    return rig, dsp


def _impulse(at: int, gain: float = 1.0, n: int = 4096) -> LinearIr:
    samples = np.zeros((n, 1))
    samples[at, 0] = gain
    return LinearIr(samples, time_zero_sample=0, fs_hz=FS_HZ)


def _reference(meas_in_gain_db: float = 0.0) -> TalkerReference:
    return TalkerReference(
        talker_id=TALKER,
        measurement_id=MeasurementId(uuid.UUID(int=1)),
        level_dbfs=-25.0,
        meas_in_gain_db=meas_in_gain_db,
        talker_out_gain_db=0.0,
        ir=_impulse(100),
        arrival_s=100 / FS_HZ,
        window_s=4e-3,
        reflection_in_window=False,
        sensitivity_dba_at_1m=None,
        calibration_id=None,
    )


def _record(
    kind: MeasurementKind, *, gain_db: float | None, reference: MeasurementId | None
) -> MeasurementRecord:
    receivers = (LobeReceiver(LOBE),) if gain_db is None else (MicAtSeat(SEAT),)
    zone_kinds = {MeasurementKind.ZONE_TO_SEAT, MeasurementKind.ZONE_TO_LOBE}
    source = ZoneSource(ZONE) if kind in zone_kinds else TalkerSource(TALKER)
    return MeasurementRecord(
        id=MeasurementId(uuid.uuid4()),
        room_id=ROOM,
        kind=kind,
        source=source,
        receivers=receivers,
        ir=_impulse(400),
        pnr_db=(60.0,),
        stimulus_level_dbfs=-25.0,
        measured_at=WHEN,
        meas_in_gain_db=gain_db,
        talker_reference_id=reference,
    )


class TestConstruction:
    def test_h_needs_two_repeats(self) -> None:
        rig, _ = _rig()
        with pytest.raises(InvalidPortValueError):
            MeasureFeedbackPaths(rig, repeats=1)

    def test_a_point_needs_one_repeat(self) -> None:
        rig, _ = _rig()
        with pytest.raises(InvalidPortValueError):
            MeasureAtPoint(rig, ir_length_s=1.0, repeats=0)


class TestRefusedBeforeAnythingMoves:
    def test_h_needs_lobes_on_the_sound_card(self) -> None:
        rig, dsp = _rig()
        with pytest.raises(InvalidPortValueError):
            MeasureFeedbackPaths(rig).run(valid_room(), cancel=CancelToken(), progress=no_progress)
        assert dsp.calls == []

    def test_a_point_needs_a_zone(self) -> None:
        rig, dsp = _rig()
        room = dataclasses.replace(valid_room(), zones=())
        with pytest.raises(InvalidPortValueError):
            MeasureAtPoint(rig, ir_length_s=1.0).run(
                room,
                MicAtSeat(room.seats[0].id),
                talker=None,
                cancel=CancelToken(),
                progress=no_progress,
            )
        assert dsp.calls == []

    def test_a_point_outside_the_room_is_refused(self) -> None:
        rig, dsp = _rig()
        with pytest.raises(InvalidPortValueError):
            MeasureAtPoint(rig, ir_length_s=1.0).run(
                valid_room(),
                MicAtSeat(SEAT),
                talker=None,
                cancel=CancelToken(),
                progress=no_progress,
            )
        assert dsp.calls == []

    def test_an_unknown_talker_is_refused(self) -> None:
        rig, dsp = _rig()
        with pytest.raises(InvalidPortValueError):
            CalibrateTalkerSimulator(rig, ir_length_s=1.0).run(
                valid_room(),
                TALKER,
                mic_calibration=None,
                calibration_id=None,
                cancel=CancelToken(),
                progress=no_progress,
            )
        assert dsp.calls == []


# Well inside the 125 Hz-8 kHz division band (L7): the regularisation (-60 dB re max|R|^2 of a
# flat R) biases the level by 1e-6 there.
_BAND_HZ = (200.0, 6_000.0)


def _freqs(n: int) -> np.ndarray:
    freqs: np.ndarray = np.fft.rfftfreq(n, d=1.0 / FS_HZ)
    return freqs[(freqs >= _BAND_HZ[0]) & (freqs <= _BAND_HZ[1])]


def _in_band(ir: LinearIr) -> np.ndarray:
    n = ir.samples.shape[0]
    freqs = np.fft.rfftfreq(n, d=1.0 / FS_HZ)
    inside = (freqs >= _BAND_HZ[0]) & (freqs <= _BAND_HZ[1])
    spectrum: np.ndarray = np.fft.rfft(ir.samples[:, 0])[inside]
    return spectrum


def _delay(delay_s: float, n: int = 4096) -> np.ndarray:
    shifted: np.ndarray = np.exp(-2j * np.pi * _freqs(n) * delay_s)
    return shifted


def test_a_calibration_without_its_id_is_refused() -> None:
    rig, dsp = _rig()
    room = dataclasses.replace(
        valid_room(),
        talker_positions=(TalkerPosition(TALKER, Point2D.from_m(2.0, 2.0), Angle.from_deg(0.0)),),
    )
    calibration = MicCalibration("M23", 94.0, -20.0, 0.0, datetime.date(2026, 12, 11))
    with pytest.raises(InvalidPortValueError):
        CalibrateTalkerSimulator(rig, ir_length_s=1.0).run(
            room,
            TALKER,
            mic_calibration=calibration,
            calibration_id=None,
            cancel=CancelToken(),
            progress=no_progress,
        )
    assert dsp.calls == []


class TestNormalisation:
    def test_d_is_referred_to_r_s_gain_before_the_division(self) -> None:
        reference = _reference(meas_in_gain_db=6.0)
        record = _record(
            MeasurementKind.TALKER_TO_SEAT, gain_db=0.0, reference=reference.measurement_id
        )

        d_hat = normalise_talker_path(record, reference)

        # D 300 samples after R, with 6 dB less CL_MeasIn gain than R: 2x once referred, moved
        # back by R's 100 samples and forward by the 1 m delay; band-limited to 125 Hz-8 kHz.
        assert _in_band(d_hat) == pytest.approx(
            10 ** (6.0 / 20.0) * _delay(300 / FS_HZ + 1.0 / 343.0), rel=1e-3
        )

    def test_m_has_no_m23_gain_to_refer(self) -> None:
        reference = _reference(meas_in_gain_db=6.0)
        record = _record(
            MeasurementKind.TALKER_TO_LOBE, gain_db=None, reference=reference.measurement_id
        )

        m_hat = normalise_talker_path(record, reference)

        assert _in_band(m_hat) == pytest.approx(_delay(300 / FS_HZ + 1.0 / 343.0), rel=1e-3)

    def test_a_path_of_another_reference_is_refused(self) -> None:
        record = _record(
            MeasurementKind.TALKER_TO_SEAT, gain_db=0.0, reference=MeasurementId(uuid.uuid4())
        )
        with pytest.raises(InvalidPortValueError):
            normalise_talker_path(record, _reference())

    def test_s_is_referred_to_r_s_gain(self) -> None:
        record = _record(MeasurementKind.ZONE_TO_SEAT, gain_db=10.0, reference=None)

        referred = refer_to_reference_gain(record, _reference(meas_in_gain_db=4.0))

        assert referred.samples[400, 0] == pytest.approx(10 ** (-6.0 / 20.0))

    def test_a_lobe_path_has_no_m23_gain_to_refer(self) -> None:
        record = _record(MeasurementKind.ZONE_TO_LOBE, gain_db=None, reference=None)
        with pytest.raises(InvalidPortValueError):
            refer_to_reference_gain(record, _reference())


def test_a_talker_reference_without_sensitivity_has_no_level_in_dba() -> None:
    assert _reference().level_dba_at_1m is None
    calibrated = dataclasses.replace(_reference(), sensitivity_dba_at_1m=100.0)
    assert calibrated.level_dba_at_1m == pytest.approx(75.0)


def test_unsteady_paths_are_those_over_the_warning() -> None:
    steady = Repeatability(REPEATABILITY_WARNING_DB, 0.1, 0.0)
    unsteady = Repeatability(REPEATABILITY_WARNING_DB + 0.01, 0.1, 0.0)
    other = LobeId(uuid.UUID(int=12))
    result = FeedbackPaths(
        lobe_ids=(LOBE, other),
        zone_ids=(ZONE,),
        ir={},
        repeatability={(ZONE, LOBE): steady, (ZONE, other): unsteady},
        rt60_s=None,
        ir_length_s=1.0,
        measurement_ids=(),
    )
    assert result.unsteady_paths == ((ZONE, other),)


def _room_with_talker(x_m: float, y_m: float, facing_deg: float) -> Room:
    talker = TalkerPosition(TALKER, Point2D.from_m(x_m, y_m), Angle.from_deg(facing_deg))
    return dataclasses.replace(valid_room(), talker_positions=(talker,))


def test_a_talker_facing_a_near_wall_is_refused_before_any_sound() -> None:
    # Review S1: 0.5 m from the wall x = 0 and facing it, the point 1 m ahead is outside.
    rig, dsp = _rig()
    with pytest.raises(InvalidPortValueError):
        CalibrateTalkerSimulator(rig, ir_length_s=1.0).run(
            _room_with_talker(0.5, 3.0, 180.0),
            TALKER,
            mic_calibration=None,
            calibration_id=None,
            cancel=CancelToken(),
            progress=no_progress,
        )
    assert dsp.calls == []


def test_d_and_m_are_refused_when_cl_talkerout_moved_since_r() -> None:
    # Review S2: the sensitivity, so the talker ceiling, holds CL_TalkerOut's gain.
    rig, dsp = _rig()
    room = _room_with_talker(2.0, 3.0, 0.0)
    reference = _reference()
    rig.store.add(
        MeasurementRecord(
            id=reference.measurement_id,
            room_id=room.id,
            kind=MeasurementKind.TALKER_REFERENCE,
            source=TalkerSource(TALKER),
            receivers=(MicAtTalkerReference(TALKER),),
            ir=_impulse(100),
            pnr_db=(60.0,),
            stimulus_level_dbfs=reference.level_dbfs,
            measured_at=WHEN,
            meas_in_gain_db=0.0,
        )
    )
    dsp.levels[(LevelPoint(LevelRole.TALKER_OUTPUT), 1)] = 6.0
    calls_before = len(dsp.calls)

    with pytest.raises(InvalidPortValueError, match="CL_TalkerOut"):
        MeasureAtPoint(rig, ir_length_s=1.0).run(
            room,
            MicAtSeat(room.seats[0].id),
            talker=reference,
            cancel=CancelToken(),
            progress=no_progress,
        )
    assert [c for c in dsp.calls[calls_before:] if c[0] != "get_level"] == []


class TestLargestT30:
    def _probe(self, *t60_s: float) -> LinearIr:
        columns = [
            exponential_noise_ir(t60_s=t60, fs_hz=FS_HZ, length_s=3.0, seed=k, noise_floor_db=-90.0)
            for k, t60 in enumerate(t60_s)
        ]
        return LinearIr(np.stack(columns, axis=1), time_zero_sample=0, fs_hz=FS_HZ)

    def test_the_longest_decay_of_any_lobe_sets_it(self) -> None:
        # Review S6: max over the lobes, not min. The max over five octave bands of one noise
        # draw sits above the true 0.8 s (the 125 Hz band scatters most): 0.86 s here, so 10 %.
        largest = largest_t30_s(self._probe(0.4, 0.8))
        assert largest == pytest.approx(0.8, rel=0.1)
        assert largest is not None
        assert largest > 0.6  # far above anything the 0.4 s lobe gives

    def test_a_decay_longer_than_the_probe_can_measure_is_capped(self) -> None:
        assert largest_t30_s(self._probe(0.5, 2.5)) == MAX_RT60_S

    def test_a_silent_probe_has_none(self) -> None:
        silent = LinearIr(np.zeros((4800, 2)), time_zero_sample=0, fs_hz=FS_HZ)
        assert largest_t30_s(silent) is None
