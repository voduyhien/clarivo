"""Contract of the ``MeasurementStore`` port, shared by every implementation.

The in-memory store (task 2.6) is the only one so far; the SQLite store (ADR-0008) joins it.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from clarivo.adapters.memory_store.measurements import InMemoryMeasurementStore
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.domain.room import RoomId
from clarivo.dsp.windowing import LinearIr
from clarivo.ports.errors import InvalidPortValueError, MeasurementNotFoundError
from clarivo.ports.measurement_store import (
    LobeReceiver,
    MeasurementId,
    MeasurementKind,
    MeasurementRecord,
    MeasurementStore,
    ZoneSource,
)

IMPLEMENTATIONS: dict[str, Callable[[], MeasurementStore]] = {
    "memory": InMemoryMeasurementStore,
}
ROOM = RoomId(uuid.uuid4())
START = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)


@pytest.fixture(params=sorted(IMPLEMENTATIONS))
def store(request: pytest.FixtureRequest) -> MeasurementStore:
    return IMPLEMENTATIONS[request.param]()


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
