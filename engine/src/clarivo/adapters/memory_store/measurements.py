"""``MeasurementStore`` in memory, for the simulated bench and tests (task 2.6).

Thread-safe: a use case runs in a worker thread (ADR-0016) while the API may read results.
Nothing survives the process; the SQLite adapter (ADR-0008) replaces it for real projects.
"""

from __future__ import annotations

import threading

from clarivo.domain.room import RoomId
from clarivo.ports.errors import InvalidPortValueError, MeasurementNotFoundError
from clarivo.ports.measurement_store import MeasurementId, MeasurementKind, MeasurementRecord


class InMemoryMeasurementStore:
    """Measurement records in a dict, in the order they were added."""

    def __init__(self) -> None:
        """Create an empty store."""
        self._lock = threading.Lock()
        self._records: dict[MeasurementId, MeasurementRecord] = {}

    def add(self, record: MeasurementRecord) -> None:
        """Store a record; an id already stored is refused."""
        with self._lock:
            if record.id in self._records:
                msg = f"measurement {record.id} is already stored"
                raise InvalidPortValueError(msg)
            self._records[record.id] = record

    def get(self, measurement_id: MeasurementId) -> MeasurementRecord:
        """The record with this id."""
        with self._lock:
            try:
                return self._records[measurement_id]
            except KeyError as error:
                msg = f"no measurement {measurement_id}"
                raise MeasurementNotFoundError(msg) from error

    def list_records(
        self, room_id: RoomId, kind: MeasurementKind | None = None
    ) -> tuple[MeasurementRecord, ...]:
        """Records of a room, optionally of one kind, oldest first."""
        with self._lock:
            found = [
                r
                for r in self._records.values()
                if r.room_id == room_id and (kind is None or r.kind is kind)
            ]
        return tuple(sorted(found, key=lambda r: r.measured_at))
