"""Unit tests for the measurement record and placement value objects (task 2.6)."""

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
        _record(kind=MeasurementKind.NOISE, source=None, stimulus_level_dbfs=None)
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
