"""Write the version-1 project folder that every later Clarivo must still open (ADR-0008).

Run once, when the version-1 layout was fixed::

    uv run python tests/data/project_files/make_v1.py

It refuses to overwrite: the committed folder is the file an engineer may still have on disk.
"""

import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from clarivo.adapters.sqlite_repo.folder import ProjectFolder
from clarivo.application.serialization import JsonObject
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.domain.room import Project, ProjectId
from clarivo.domain.templates import classroom
from clarivo.domain.units import UnitSystem
from clarivo.dsp.windowing import LinearIr
from clarivo.ports.measurement_store import (
    LobeReceiver,
    MeasurementId,
    MeasurementKind,
    MeasurementRecord,
    ZoneSource,
)

TARGET = Path(__file__).parent / "v1" / "classroom.clarivo"
PROJECT_ID = ProjectId(uuid.UUID(int=1))
MEASUREMENT_ID = MeasurementId(uuid.UUID(int=2))
SNAPSHOT: JsonObject = {"CL_Master": {"mute": True}}


def expected_project() -> Project:
    """The project stored in the folder."""
    ids = iter(range(100, 100_000))
    room = classroom(new_id=lambda: uuid.UUID(int=next(ids)))
    return Project(PROJECT_ID, "Trường A", "Khách", "Hà Nội", "Hiển", UnitSystem.METRIC, (room,))


def expected_record() -> MeasurementRecord:
    """The measurement stored in the folder; its IR is exact in float32."""
    room = expected_project().rooms[0]
    samples = np.zeros((64, 1))
    samples[8, 0] = 0.5
    return MeasurementRecord(
        id=MEASUREMENT_ID,
        room_id=room.id,
        kind=MeasurementKind.ZONE_TO_LOBE,
        source=ZoneSource(ZoneId(uuid.UUID(int=3))),
        receivers=(LobeReceiver(LobeId(uuid.UUID(int=4))),),
        ir=LinearIr(samples, time_zero_sample=4, fs_hz=48_000.0),
        pnr_db=(61.5,),
        stimulus_level_dbfs=-20.0,
        measured_at=datetime(2026, 12, 13, 9, 0, tzinfo=UTC),
    )


def main() -> int:
    """Write the folder."""
    if TARGET.exists():
        sys.stderr.write(f"{TARGET} exists; it is never rewritten\n")
        return 1
    folder = ProjectFolder.create(TARGET, expected_project())
    try:
        folder.add(expected_record())
        folder.save_snapshot("before-apply", SNAPSHOT)
    finally:
        folder.close()
    for empty in (TARGET / "reports",):
        (empty / ".keep").write_text("")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
