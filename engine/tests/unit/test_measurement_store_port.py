"""Unit tests for the measurement record and placement value objects (task 2.6)."""

import math
import uuid
from datetime import UTC, datetime

import numpy as np
import pytest

from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.domain.people import MeasurementPointId, SeatId, TalkerPositionId
from clarivo.domain.room import RoomId
from clarivo.dsp.windowing import LinearIr
from clarivo.ports.errors import InvalidPortValueError
from clarivo.ports.measurement_store import (
    CalibrationId,
    LobeReceiver,
    MeasurementId,
    MeasurementKind,
    MeasurementRecord,
    OutputSource,
    TalkerSource,
    ZoneSource,
)
from clarivo.ports.placement import MicAtPoint, MicAtSeat, MicAtTalkerReference, TalkerAt

FS_HZ = 48_000.0
ROOM = RoomId(uuid.uuid4())
LOBE = LobeReceiver(LobeId(uuid.uuid4()))
SEAT = MicAtSeat(SeatId(uuid.uuid4()))
TALKER_SOURCE = TalkerSource(TalkerPositionId(uuid.uuid4()))


def _ir(n_channels: int) -> LinearIr:
    return LinearIr(samples=np.zeros((64, n_channels)), time_zero_sample=8, fs_hz=FS_HZ)


def _record(**changes: object) -> MeasurementRecord:
    fields: dict[str, object] = {
        "id": MeasurementId(uuid.uuid4()),
        "room_id": ROOM,
        "kind": MeasurementKind.ZONE_TO_LOBE,
        "source": ZoneSource(ZoneId(uuid.uuid4())),
        "receivers": (LOBE,),
        "ir": _ir(1),
        "pnr_db": (70.0,),
        "stimulus_level_dbfs": -20.0,
        "measured_at": datetime(2026, 12, 10, tzinfo=UTC),
    }
    fields.update(changes)
    return MeasurementRecord(**fields)  # type: ignore[arg-type]


class TestMeasurementRecord:
    def test_a_valid_record(self) -> None:
        record = _record()
        assert record.repeat_index == 0
        assert record.talker_reference_id is None

    def test_one_ir_column_per_receiver(self) -> None:
        with pytest.raises(InvalidPortValueError):
            _record(ir=_ir(2))

    def test_one_pnr_per_receiver(self) -> None:
        with pytest.raises(InvalidPortValueError):
            _record(pnr_db=(70.0, 60.0))

    def test_at_least_one_receiver(self) -> None:
        with pytest.raises(InvalidPortValueError):
            _record(receivers=(), ir=_ir(0), pnr_db=())

    def test_noise_has_no_source_and_every_other_kind_has_one(self) -> None:
        _record(
            kind=MeasurementKind.NOISE, source=None, stimulus_level_dbfs=None, pnr_db=(-math.inf,)
        )
        with pytest.raises(InvalidPortValueError):
            _record(kind=MeasurementKind.NOISE)
        with pytest.raises(InvalidPortValueError):
            _record(source=None)

    @pytest.mark.parametrize(
        ("kind", "source"),
        [
            (MeasurementKind.ZONE_TO_LOBE, OutputSource(1)),
            (MeasurementKind.LINE_CHECK, ZoneSource(ZoneId(uuid.uuid4()))),
            (MeasurementKind.TALKER_TO_SEAT, ZoneSource(ZoneId(uuid.uuid4()))),
            (MeasurementKind.ZONE_TO_SEAT, TalkerSource(TalkerPositionId(uuid.uuid4()))),
        ],
    )
    def test_source_must_suit_the_kind(self, kind: MeasurementKind, source: object) -> None:
        with pytest.raises(InvalidPortValueError):
            _record(kind=kind, source=source)

    def test_talker_paths_name_their_reference(self) -> None:
        talker = TalkerSource(TalkerPositionId(uuid.uuid4()))
        reference = MeasurementId(uuid.uuid4())
        record = _record(
            kind=MeasurementKind.TALKER_TO_LOBE, source=talker, talker_reference_id=reference
        )
        assert record.talker_reference_id == reference
        with pytest.raises(InvalidPortValueError):
            _record(kind=MeasurementKind.TALKER_TO_LOBE, source=talker)

    def test_only_talker_paths_name_a_reference(self) -> None:
        with pytest.raises(InvalidPortValueError):
            _record(talker_reference_id=MeasurementId(uuid.uuid4()))

    def test_measurement_mic_paths_record_its_gain(self) -> None:
        with pytest.raises(InvalidPortValueError):
            _record(kind=MeasurementKind.ZONE_TO_SEAT, receivers=(SEAT,))
        record = _record(kind=MeasurementKind.ZONE_TO_SEAT, receivers=(SEAT,), meas_in_gain_db=30.0)
        assert record.meas_in_gain_db == 30.0

    def test_time_must_be_timezone_aware(self) -> None:
        with pytest.raises(InvalidPortValueError):
            _record(measured_at=datetime(2026, 12, 10))

    def test_repeat_index_is_not_negative(self) -> None:
        with pytest.raises(InvalidPortValueError):
            _record(repeat_index=-1)

    @pytest.mark.parametrize("level", [float("nan"), 1.0])
    def test_stimulus_level_is_finite_and_at_most_full_scale(self, level: float) -> None:
        with pytest.raises(InvalidPortValueError):
            _record(stimulus_level_dbfs=level)

    def test_pnr_is_not_nan(self) -> None:
        with pytest.raises(InvalidPortValueError):
            _record(pnr_db=(float("nan"),))


class TestMoreRules:
    @pytest.mark.parametrize(
        ("kind", "source", "receivers"),
        [
            (MeasurementKind.ZONE_TO_LOBE, ZoneSource(ZoneId(uuid.uuid4())), (SEAT,)),
            (MeasurementKind.ZONE_TO_SEAT, ZoneSource(ZoneId(uuid.uuid4())), (LOBE,)),
            (MeasurementKind.TALKER_TO_SEAT, TALKER_SOURCE, (LOBE,)),
            (MeasurementKind.TALKER_TO_LOBE, TALKER_SOURCE, (SEAT,)),
            (MeasurementKind.TALKER_REFERENCE, TALKER_SOURCE, (SEAT,)),
            (MeasurementKind.TALKER_REFERENCE, TALKER_SOURCE, (LOBE,)),
        ],
    )
    def test_receivers_must_suit_the_kind(
        self, kind: MeasurementKind, source: object, receivers: tuple[object, ...]
    ) -> None:
        reference = (
            MeasurementId(uuid.uuid4())
            if kind in (MeasurementKind.TALKER_TO_SEAT, MeasurementKind.TALKER_TO_LOBE)
            else None
        )
        with pytest.raises(InvalidPortValueError):
            _record(
                kind=kind,
                source=source,
                receivers=receivers,
                talker_reference_id=reference,
                meas_in_gain_db=30.0,
            )

    def test_line_check_hears_the_m23_and_lobes_together(self) -> None:
        record = _record(
            kind=MeasurementKind.LINE_CHECK,
            source=OutputSource(3),
            receivers=(SEAT, LOBE),
            ir=_ir(2),
            pnr_db=(60.0, 50.0),
            meas_in_gain_db=30.0,
        )
        assert record.receivers == (SEAT, LOBE)

    def test_a_noise_recording_has_no_stimulus_level(self) -> None:
        with pytest.raises(InvalidPortValueError):
            _record(kind=MeasurementKind.NOISE, source=None, pnr_db=(-math.inf,))

    def test_a_sweep_has_a_stimulus_level(self) -> None:
        with pytest.raises(InvalidPortValueError):
            _record(stimulus_level_dbfs=None)

    def test_full_scale_is_allowed(self) -> None:
        assert _record(stimulus_level_dbfs=0.0).stimulus_level_dbfs == 0.0

    @pytest.mark.parametrize("gain", [math.nan, math.inf])
    def test_meas_in_gain_is_finite(self, gain: float) -> None:
        with pytest.raises(InvalidPortValueError):
            _record(kind=MeasurementKind.ZONE_TO_SEAT, receivers=(SEAT,), meas_in_gain_db=gain)

    def test_a_reference_is_measured_in_front_of_its_own_talker(self) -> None:
        mine = TalkerPositionId(uuid.uuid4())
        other = TalkerPositionId(uuid.uuid4())
        good = _record(
            kind=MeasurementKind.TALKER_REFERENCE,
            source=TalkerSource(mine),
            receivers=(MicAtTalkerReference(mine),),
            meas_in_gain_db=30.0,
        )
        assert good.kind is MeasurementKind.TALKER_REFERENCE
        with pytest.raises(InvalidPortValueError):
            _record(
                kind=MeasurementKind.TALKER_REFERENCE,
                source=TalkerSource(mine),
                receivers=(MicAtTalkerReference(other),),
                meas_in_gain_db=30.0,
            )

    def test_a_receiver_is_listed_once(self) -> None:
        with pytest.raises(InvalidPortValueError):
            _record(receivers=(LOBE, LOBE), ir=_ir(2), pnr_db=(70.0, 70.0))

    def test_there_is_one_m23(self) -> None:
        other = MicAtSeat(SeatId(uuid.uuid4()))
        with pytest.raises(InvalidPortValueError):
            _record(
                kind=MeasurementKind.ZONE_TO_SEAT,
                receivers=(SEAT, other),
                ir=_ir(2),
                pnr_db=(70.0, 70.0),
                meas_in_gain_db=30.0,
            )

    def test_minus_infinite_pnr_belongs_to_noise_only(self) -> None:
        with pytest.raises(InvalidPortValueError):
            _record(pnr_db=(-math.inf,))
        with pytest.raises(InvalidPortValueError):
            _record(kind=MeasurementKind.NOISE, source=None, stimulus_level_dbfs=None)

    def test_a_noiseless_simulated_path_has_infinite_pnr(self) -> None:
        assert _record(pnr_db=(math.inf,)).pnr_db == (math.inf,)

    def test_calibration_id_is_not_blank(self) -> None:
        assert _record(calibration_id=CalibrationId("M23-2026-12")).calibration_id
        with pytest.raises(InvalidPortValueError):
            _record(calibration_id=CalibrationId("  "))


class TestPlacements:
    def test_placements_are_values(self) -> None:
        point = MeasurementPointId(uuid.uuid4())
        talker = TalkerPositionId(uuid.uuid4())
        assert MicAtPoint(point) == MicAtPoint(point)
        # The M23 at a talker's reference and the talker simulator there are different requests.
        assert MicAtTalkerReference(talker) != TalkerAt(talker)  # type: ignore[comparison-overlap]

    def test_output_source_is_a_tesira_output_number(self) -> None:
        with pytest.raises(InvalidPortValueError):
            OutputSource(0)
