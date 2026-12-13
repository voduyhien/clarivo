"""Write the digests of every fingerprint part of one rich room, once (task 3.2, review W4).

The room is the first room of the first golden project (``serialization/projects_v1.json``),
which has zones with loudspeakers, outputs, lobes with inputs, talkers, seats and points.
``test_staleness_golden`` recomputes every digest and must find the same ones: a change of
the digest rules would make every stored measurement look changed.

Run only when ``FINGERPRINT_VERSION`` was raised on purpose::

    uv run python tests/data/staleness/make_fingerprints.py

It refuses to overwrite an existing file: the file of a version is never edited.
"""

import json
import sys
from pathlib import Path

from clarivo.application.serialization import JsonValue, from_json
from clarivo.application.staleness import FINGERPRINT_VERSION, ROOM_PART, digest
from clarivo.domain.room import Project, Room

HERE = Path(__file__).parent
SOURCE = HERE.parent / "serialization" / "projects_v1.json"
TARGET = HERE / f"fingerprints_v{FINGERPRINT_VERSION}.json"


def golden_room() -> Room:
    """The room whose parts are digested."""
    data: JsonValue = json.loads(SOURCE.read_text(encoding="utf-8"))
    assert isinstance(data, list)
    project = from_json(Project, data[0])
    return project.rooms[0]


def part_keys(room: Room) -> list[str]:
    """One key for every part of the room."""
    return sorted(
        {
            ROOM_PART,
            *(f"zone:{z.id}" for z in room.zones),
            *(f"output:{c.tesira_output}" for z in room.zones for c in z.output_channels),
            *(f"lobe:{lobe.id}" for _, lobe in room.lobes),
            *(f"talker:{t.id}" for t in room.talker_positions),
            *(f"seat:{s.id}" for s in room.seats),
            *(f"point:{p.id}" for p in room.measurement_points),
        }
    )


def main() -> int:
    """Write the file."""
    if TARGET.exists():
        sys.stderr.write(f"{TARGET} exists; it is never rewritten\n")
        return 1
    room = golden_room()
    digests = {key: digest(room, key) for key in part_keys(room)}
    TARGET.write_text(json.dumps(digests, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
