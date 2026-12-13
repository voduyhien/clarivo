"""Which measurements must be taken again after the room changed (ADR-0008, decision P1).

A measurement records, when it is taken, a fingerprint: one digest per thing its path depended
on. Later the same digests are computed on the current room and compared. Records are flagged,
never deleted.

What a path depends on (decision P1, proposed 2026-12-13, Hiển to confirm):

========================  ==============================================================
Part                      Contents
========================  ==============================================================
``room``                  walls, ceiling, floor regions, tables, boards, lecterns,
                          obstacles. A change only **warns** (P1: "chỉ cảnh báo")
``zone:<id>``             the zone's output channels and its loudspeakers (S and H)
``output:<n>``            the wiring of Tesira output n: its number and the loudspeaker
                          ids on it (line check). Moving a loudspeaker does not change it
``talker:<id>``           the talker position (D, M and the talker reference R)
``lobe:<id>``             the lobe, its array's position and turn, its Tesira input (H, M)
``seat:<id>``             the seat's ear point (S and D at the seat)
``point:<id>``            the measurement point (S and D there)
========================  ==============================================================

- A line check depends on its output only; a noise recording on nothing in the plan.
- Every other kind depends on ``room`` plus its source and receivers.
- Names, notes and the talker's vocal effort (a prediction setting) are left out of digests.

A change of the digest rules makes every stored fingerprint look changed. So the rules carry
``FINGERPRINT_VERSION``, pinned by a golden file (``tests/data/staleness``); a record with
another version, or none, is reported as *unknown*, never as invalid.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from clarivo.application.serialization import JsonValue, to_json
from clarivo.domain.devices import SpeakerId
from clarivo.domain.room import Room
from clarivo.ports.measurement_store import (
    Fingerprint,
    FingerprintPart,
    LobeReceiver,
    MeasurementKind,
    OutputSource,
    PathSource,
    Receiver,
    TalkerSource,
    ZoneSource,
)
from clarivo.ports.placement import MicAtPoint, MicAtSeat, MicAtTalkerReference

FINGERPRINT_VERSION: Final = 1
ROOM_PART: Final = "room"
ABSENT: Final = "absent"
# Reported as a warning when a record has no fingerprint, or one made with other rules.
UNKNOWN: Final = "fingerprint:unknown"
# Parts whose change only warns (decision P1).
WARN_ONLY_PARTS: Final = frozenset({ROOM_PART})
# Keys left out of every digest: they name things or set predictions, they do not place them.
_IGNORED_KEYS: Final = frozenset({"name", "notes", "vocal_effort"})
# 128 bits of SHA-256: collisions between two states of one room are out of the question.
_DIGEST_HEX_CHARS: Final = 32


@dataclass(frozen=True, slots=True)
class Staleness:
    """How a measurement stands against the room as it is now.

    Attributes:
        invalid: Parts that changed and require measuring again, sorted.
        warnings: Parts that changed but only warn, or :data:`UNKNOWN`, sorted.
    """

    invalid: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def usable(self) -> bool:
        """Whether the measurement may still be used."""
        return not self.invalid


def fingerprint(
    room: Room,
    kind: MeasurementKind,
    source: PathSource | None,
    receivers: tuple[Receiver, ...],
) -> Fingerprint:
    """The fingerprint of a path of ``kind`` measured in ``room`` now."""
    if kind is MeasurementKind.NOISE:
        keys: set[str] = set()
    elif kind is MeasurementKind.LINE_CHECK:
        keys = set(_source_keys(source))
    else:
        keys = {
            ROOM_PART,
            *_source_keys(source),
            *(k for r in receivers for k in _receiver_keys(r)),
        }
    parts = tuple(FingerprintPart(key, digest(room, key)) for key in sorted(keys))
    return Fingerprint(parts, FINGERPRINT_VERSION)


def assess(room: Room, recorded: Fingerprint | None) -> Staleness:
    """Compare ``recorded`` with ``room`` now."""
    if recorded is None or recorded.version != FINGERPRINT_VERSION:
        return Staleness(warnings=(UNKNOWN,))
    changed = [p.key for p in recorded.parts if digest(room, p.key) != p.digest]
    return Staleness(
        invalid=tuple(k for k in changed if k not in WARN_ONLY_PARTS),
        warnings=tuple(k for k in changed if k in WARN_ONLY_PARTS),
    )


def digest(room: Room, key: str) -> str:
    """The digest of one part of ``room`` now; :data:`ABSENT` if its object is gone."""
    state = _state(room, key)
    if state is None:
        return ABSENT
    text = json.dumps(_without_ignored(state), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:_DIGEST_HEX_CHARS]


def _source_keys(source: PathSource | None) -> Iterator[str]:
    if isinstance(source, ZoneSource):
        yield f"zone:{source.zone_id}"
    elif isinstance(source, OutputSource):
        yield f"output:{source.tesira_output}"
    elif isinstance(source, TalkerSource):
        yield f"talker:{source.talker_id}"


def _receiver_keys(receiver: Receiver) -> Iterator[str]:
    if isinstance(receiver, LobeReceiver):
        yield f"lobe:{receiver.lobe_id}"
    elif isinstance(receiver, MicAtSeat):
        yield f"seat:{receiver.seat_id}"
    elif isinstance(receiver, MicAtPoint):
        yield f"point:{receiver.point_id}"
    elif isinstance(receiver, MicAtTalkerReference):
        yield f"talker:{receiver.talker_id}"


def _state(room: Room, key: str) -> JsonValue:  # noqa: PLR0911 - one case per part kind
    kind, _, ident = key.partition(":")
    if kind == ROOM_PART:
        return [
            to_json(room.outline),
            to_json(room.ceiling_height),
            to_json(room.floor),
            *(to_json(x) for x in (*room.tables, *room.boards, *room.lecterns, *room.obstacles)),
        ]
    if kind == "zone":
        zone = next((z for z in room.zones if str(z.id) == ident), None)
        if zone is None:
            return None
        ids = {i for channel in zone.output_channels for i in channel.speaker_ids}
        return [to_json(zone), *_speakers(room, ids)]
    if kind == "output":
        channel = next(
            (c for z in room.zones for c in z.output_channels if str(c.tesira_output) == ident),
            None,
        )
        if channel is None:
            return None
        speaker_ids: list[JsonValue] = [str(i) for i in sorted(channel.speaker_ids, key=str)]
        return {"tesira_output": channel.tesira_output, "speaker_ids": speaker_ids}
    if kind == "lobe":
        return _lobe_state(room, ident)
    found: object = None
    if kind == "talker":
        found = next((t for t in room.talker_positions if str(t.id) == ident), None)
    elif kind == "seat":
        found = next((t for t in room.seats if str(t.id) == ident), None)
    elif kind == "point":
        found = next((t for t in room.measurement_points if str(t.id) == ident), None)
    return None if found is None else to_json(found)


def _lobe_state(room: Room, ident: str) -> JsonValue:
    for array, lobe in room.lobes:
        if str(lobe.id) == ident:
            inputs = [to_json(i) for i in room.channel_map.lobe_inputs if i.lobe_id == lobe.id]
            return [to_json(lobe), to_json(array.position), to_json(array.rotation), *inputs]
    return None


def _speakers(room: Room, ids: set[SpeakerId]) -> list[JsonValue]:
    return [to_json(s) for s in sorted(room.speakers, key=lambda s: str(s.id)) if s.id in ids]


def _without_ignored(value: JsonValue) -> JsonValue:
    if isinstance(value, dict):
        return {k: _without_ignored(v) for k, v in value.items() if k not in _IGNORED_KEYS}
    if isinstance(value, list):
        return [_without_ignored(v) for v in value]
    return value
