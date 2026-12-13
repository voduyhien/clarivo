"""Contract of the ``MeasurementStore`` port, shared by every implementation.

Run on the in-memory store (task 2.6) and on a ``.clarivo`` project folder (ADR-0008, task 3.2).
The folder keeps IRs as float32 WAV, so its samples equal the input to float32 precision.
"""

import dataclasses
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

from clarivo.adapters.memory_store.measurements import InMemoryMeasurementStore
from clarivo.adapters.sqlite_repo.folder import ProjectFolder
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.domain.people import SeatId, TalkerPositionId
from clarivo.domain.room import Project, ProjectId, RoomId
from clarivo.domain.units import UnitSystem
from clarivo.dsp.windowing import LinearIr
from clarivo.ports.errors import InvalidPortValueError, MeasurementNotFoundError
from clarivo.ports.measurement_store import (
    CalibrationId,
    Fingerprint,
    FingerprintPart,
    LobeReceiver,
    MeasurementId,
    MeasurementKind,
    MeasurementRecord,
    MeasurementStore,
    OutputSource,
    SessionId,
    TalkerSource,
    ZoneSource,
)
from clarivo.ports.placement import MicAtSeat


def _folder(tmp_path: Path) -> ProjectFolder:
    project = Project(ProjectId(uuid.uuid4()), "P", "", "", "", UnitSystem.METRIC)
    return ProjectFolder.create(tmp_path / "p.clarivo", project)


IMPLEMENTATIONS: dict[str, Callable[[Path], MeasurementStore]] = {
    "memory": lambda _: InMemoryMeasurementStore(),
    "sqlite": _folder,
}
ROOM = RoomId(uuid.uuid4())
START = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)


@pytest.fixture(params=sorted(IMPLEMENTATIONS))
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[MeasurementStore]:
    made = IMPLEMENTATIONS[request.param](tmp_path)
    yield made
    if isinstance(made, ProjectFolder):
        made.close()


def _record(
    *, room: RoomId = ROOM, minutes: int = 0, kind: MeasurementKind = MeasurementKind.ZONE_TO_LOBE
) -> MeasurementRecord:
    noise = kind is MeasurementKind.NOISE
    return MeasurementRecord(
        id=MeasurementId(uuid.uuid4()),
        room_id=room,
        kind=kind,
        source=None if noise else ZoneSource(ZoneId(uuid.uuid4())),
        receivers=(LobeReceiver(LobeId(uuid.uuid4())),),
        ir=LinearIr(samples=np.ones((16, 1)), time_zero_sample=4, fs_hz=48_000.0),
        pnr_db=(-np.inf,) if noise else (70.0,),
        stimulus_level_dbfs=None if noise else -20.0,
        measured_at=START + timedelta(minutes=minutes),
    )


def test_a_record_reads_back_by_id(store: MeasurementStore) -> None:
    record = _record()
    store.add(record)
    got = store.get(record.id)
    assert got.id == record.id
    assert np.array_equal(got.ir.samples, record.ir.samples)


def test_an_unknown_id_is_not_found(store: MeasurementStore) -> None:
    with pytest.raises(MeasurementNotFoundError):
        store.get(MeasurementId(uuid.uuid4()))


def test_the_same_id_cannot_be_added_twice(store: MeasurementStore) -> None:
    record = _record()
    store.add(record)
    with pytest.raises(InvalidPortValueError):
        store.add(record)


def test_list_is_per_room_and_oldest_first(store: MeasurementStore) -> None:
    late, early = _record(minutes=5), _record(minutes=1)
    store.add(late)
    store.add(early)
    store.add(_record(room=RoomId(uuid.uuid4())))
    assert [r.id for r in store.list_records(ROOM)] == [early.id, late.id]


def test_list_filters_by_kind(store: MeasurementStore) -> None:
    h = _record()
    noise = _record(kind=MeasurementKind.NOISE)
    store.add(h)
    store.add(noise)
    assert [r.id for r in store.list_records(ROOM, MeasurementKind.NOISE)] == [noise.id]
    assert store.list_records(ROOM, MeasurementKind.ZONE_TO_SEAT) == ()


def test_every_field_reads_back(store: MeasurementStore) -> None:
    # A line check: an M23 placement and a lobe together, a non-UTC zone, an infinite PNR.
    rng = np.random.default_rng(1)
    record = MeasurementRecord(
        id=MeasurementId(uuid.uuid4()),
        room_id=ROOM,
        kind=MeasurementKind.LINE_CHECK,
        source=OutputSource(3),
        receivers=(MicAtSeat(SeatId(uuid.uuid4())), LobeReceiver(LobeId(uuid.uuid4()))),
        ir=LinearIr(rng.standard_normal((300, 2)), time_zero_sample=17, fs_hz=44_100.0),
        pnr_db=(np.inf, 41.25),
        stimulus_level_dbfs=-18.5,
        measured_at=datetime(2026, 12, 13, 9, 30, 1, 123456, tzinfo=timezone(timedelta(hours=7))),
        repeat_index=2,
        meas_in_gain_db=12.5,
        calibration_id=CalibrationId("m23-2026-12"),
        session_id=SessionId(uuid.uuid4()),
        fingerprint=Fingerprint(
            (FingerprintPart("output:3", "ab12"), FingerprintPart("room", "cd34"))
        ),
    )
    store.add(record)
    got = store.get(record.id)
    # IR samples equal the input to float32 precision (ADR-0008 stores float32 WAV): rounding
    # to nearest float32 is off by at most half its epsilon, relative.
    np.testing.assert_allclose(
        got.ir.samples, record.ir.samples, rtol=float(np.finfo(np.float32).eps) / 2, atol=0.0
    )
    assert dataclasses.replace(got, ir=record.ir) == record
    assert got.ir.time_zero_sample == 17
    assert got.ir.fs_hz == 44_100.0
    assert got.measured_at.utcoffset() == timedelta(hours=7)


def test_a_talker_record_keeps_its_reference(store: MeasurementStore) -> None:
    record = MeasurementRecord(
        id=MeasurementId(uuid.uuid4()),
        room_id=ROOM,
        kind=MeasurementKind.TALKER_TO_LOBE,
        source=TalkerSource(TalkerPositionId(uuid.uuid4())),
        receivers=(LobeReceiver(LobeId(uuid.uuid4())),),
        ir=LinearIr(samples=np.ones((16, 1)), time_zero_sample=4, fs_hz=48_000.0),
        pnr_db=(55.0,),
        stimulus_level_dbfs=-20.0,
        measured_at=START,
        talker_reference_id=MeasurementId(uuid.uuid4()),
    )
    store.add(record)
    got = store.get(record.id)
    np.testing.assert_array_equal(got.ir.samples, record.ir.samples)  # ones are exact in float32
    assert dataclasses.replace(got, ir=record.ir) == record


def test_records_at_the_same_time_keep_their_order(store: MeasurementStore) -> None:
    first, second = _record(minutes=3), _record(minutes=3)
    store.add(first)
    store.add(second)
    assert [r.id for r in store.list_records(ROOM)] == [first.id, second.id]


def test_time_zones_are_ordered_by_the_instant(store: MeasurementStore) -> None:
    # 09:00+07:00 is 02:00 UTC, before 08:00 UTC of the other record.
    hanoi = dataclasses.replace(
        _record(), measured_at=datetime(2026, 12, 13, 9, tzinfo=timezone(timedelta(hours=7)))
    )
    utc = dataclasses.replace(_record(), measured_at=datetime(2026, 12, 13, 8, tzinfo=UTC))
    store.add(utc)
    store.add(hanoi)
    assert [r.id for r in store.list_records(ROOM)] == [hanoi.id, utc.id]
