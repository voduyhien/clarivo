"""Write the JSON of measurement, session and workflow rows once (task 3.2, review S5).

``golden_rows()`` stores every ``MeasurementKind``, every source and receiver class, every
``WorkflowStep`` and every optional field with a value at least once; ``test_row_golden``
checks that, and that the folder still writes and reads exactly this JSON. Ids are fixed.

Run only for a new file version, with a migration for older files::

    uv run python tests/data/project_files/make_rows_golden.py

It refuses to overwrite: the rows of a version are never edited.
"""

import json
import sys
import uuid
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from clarivo.adapters.sqlite_repo import folder as folder_module
from clarivo.adapters.sqlite_repo import schema
from clarivo.application.serialization import JsonObject, to_json
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.domain.people import MeasurementPointId, SeatId, TalkerPositionId
from clarivo.domain.room import RoomId
from clarivo.dsp.windowing import LinearIr
from clarivo.ports.measurement_store import (
    CalibrationId,
    Fingerprint,
    FingerprintPart,
    LobeReceiver,
    MeasurementId,
    MeasurementKind,
    MeasurementRecord,
    OutputSource,
    PathSource,
    Receiver,
    SessionId,
    TalkerSource,
    ZoneSource,
)
from clarivo.ports.placement import MicAtPoint, MicAtSeat, MicAtTalkerReference
from clarivo.ports.project_state import (
    MeasurementSession,
    RoomConditions,
    WorkflowState,
    WorkflowStep,
)

TARGET = Path(__file__).parent / f"rows_v{schema.SCHEMA_VERSION}.json"
ROOM = RoomId(uuid.UUID(int=1))
ZONE = ZoneSource(ZoneId(uuid.UUID(int=2)))
TALKER = TalkerSource(TalkerPositionId(uuid.UUID(int=3)))
LOBE = LobeReceiver(LobeId(uuid.UUID(int=4)))
SEAT = MicAtSeat(SeatId(uuid.UUID(int=5)))
POINT = MicAtPoint(MeasurementPointId(uuid.UUID(int=6)))
REFERENCE = MicAtTalkerReference(TALKER.talker_id)
REFERENCE_ID = MeasurementId(uuid.UUID(int=7))
SESSION = SessionId(uuid.UUID(int=8))
HANOI = timezone(timedelta(hours=7))


def _record(
    n: int, kind: MeasurementKind, source: PathSource | None, receivers: tuple[Receiver, ...]
) -> MeasurementRecord:
    mic = any(not isinstance(r, LobeReceiver) for r in receivers)
    noise = source is None
    return MeasurementRecord(
        id=REFERENCE_ID
        if kind is MeasurementKind.TALKER_REFERENCE
        else MeasurementId(uuid.UUID(int=100 + n)),
        room_id=ROOM,
        kind=kind,
        source=source,
        receivers=receivers,
        ir=LinearIr(np.zeros((4, len(receivers))), time_zero_sample=1, fs_hz=48_000.0),
        pnr_db=tuple(
            -np.inf if noise else (np.inf if i == 0 else 61.25) for i in range(len(receivers))
        ),
        stimulus_level_dbfs=None if noise else -18.5,
        measured_at=datetime(2026, 12, 13, 18, n, tzinfo=HANOI),
        repeat_index=n % 2,
        meas_in_gain_db=24.0 if mic else None,
        talker_reference_id=(
            REFERENCE_ID
            if kind in (MeasurementKind.TALKER_TO_LOBE, MeasurementKind.TALKER_TO_SEAT)
            else None
        ),
        calibration_id=CalibrationId("m23-2026-12") if mic else None,
        session_id=SESSION if n % 2 else None,
        fingerprint=Fingerprint(
            (FingerprintPart("room", "c4a4"), FingerprintPart(f"x:{n}", "absent"))
        )
        if n % 2
        else None,
    )


def golden_records() -> list[MeasurementRecord]:
    """One record of every kind, between them every source and receiver class."""
    return [
        _record(0, MeasurementKind.LINE_CHECK, OutputSource(3), (LOBE, POINT)),
        _record(1, MeasurementKind.NOISE, None, (LOBE, SEAT)),
        _record(2, MeasurementKind.ZONE_TO_LOBE, ZONE, (LOBE,)),
        _record(3, MeasurementKind.ZONE_TO_SEAT, ZONE, (SEAT,)),
        _record(4, MeasurementKind.TALKER_REFERENCE, TALKER, (REFERENCE,)),
        _record(5, MeasurementKind.TALKER_TO_LOBE, TALKER, (LOBE,)),
        _record(6, MeasurementKind.TALKER_TO_SEAT, TALKER, (POINT,)),
    ]


def golden_sessions() -> list[MeasurementSession]:
    """A session with every condition known, and one with none."""
    return [
        MeasurementSession(
            SESSION,
            ROOM,
            datetime(2026, 12, 13, 18, tzinfo=HANOI),
            "Hiển",
            RoomConditions(doors_open=True, hvac_on=False, occupants=2, notes="mưa"),
        ),
        MeasurementSession(
            SessionId(uuid.UUID(int=9)), ROOM, datetime(2026, 12, 14, tzinfo=UTC), ""
        ),
    ]


def golden_workflows() -> list[WorkflowState]:
    """One state per step; the first has a connection time."""
    return [
        WorkflowState(
            RoomId(uuid.UUID(int=200 + step.value)),
            step,
            datetime(2026, 12, 13, 18, tzinfo=UTC) if step is WorkflowStep.LAYOUT else None,
        )
        for step in WorkflowStep
    ]


def golden_rows() -> JsonObject:
    """The stored JSON of every golden row, by table."""
    return {
        "measurements": [
            {"kind": r.kind.value, "data": to_json(folder_module._record_data(r))}
            for r in golden_records()
        ],
        "sessions": [to_json(folder_module._session_data(s)) for s in golden_sessions()],
        "workflow": [to_json(folder_module._workflow_data(w)) for w in golden_workflows()],
    }


def main() -> int:
    """Write the file."""
    if TARGET.exists():
        sys.stderr.write(f"{TARGET} exists; it is never rewritten\n")
        return 1
    text = json.dumps(golden_rows(), indent=1, ensure_ascii=False, sort_keys=True)
    TARGET.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
