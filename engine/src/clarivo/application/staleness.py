"""Which measurements must be taken again after the room changed (ADR-0008, decision P1).

A measurement records, when it is taken, a fingerprint: one digest per thing its path depended
on. Later the same digests are computed on the current room; a part whose digest changed (or
whose object is gone) makes the measurement stale. Stale records are flagged, never deleted.

What a path depends on (decision P1, proposed 2026-12-13, Hiển to confirm):

========================  ==============================================================
Part                      Contents
========================  ==============================================================
``room``                  walls, ceiling, floor regions, tables, boards, lecterns,
                          obstacles: every acoustic measurement of the room
``zone:<id>``             the zone's output channels and its loudspeakers (S and H)
``output:<n>``            Tesira output n and the loudspeakers on it (line check)
``talker:<id>``           the talker position (D, M and the talker reference R)
``lobe:<id>``             the lobe, its array's position and turn, its Tesira input (H, M)
``seat:<id>``             the seat's ear point (S and D at the seat)
``point:<id>``            the measurement point (S and D there)
========================  ==============================================================

Names and notes are left out of every digest: renaming changes nothing acoustic.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from typing import Final

from clarivo.application.serialization import JsonValue, to_json
from clarivo.domain.devices import SpeakerId
from clarivo.domain.room import Room
from clarivo.ports.measurement_store import (
    Fingerprint,
    FingerprintPart,
    LobeReceiver,
    OutputSource,
    PathSource,
    Receiver,
    TalkerSource,
    ZoneSource,
)
from clarivo.ports.placement import MicAtPoint, MicAtSeat, MicAtTalkerReference

ROOM_PART: Final = "room"
ABSENT: Final = "absent"
# Keys left out of every digest: they name things, they do not place them.
_LABEL_KEYS: Final = frozenset({"name", "notes"})
# 128 bits of SHA-256: collisions between two states of one room are out of the question.
_DIGEST_HEX_CHARS: Final = 32


def fingerprint(
    room: Room, source: PathSource | None, receivers: tuple[Receiver, ...]
) -> Fingerprint:
    """The fingerprint of a path measured in ``room`` now."""
    keys = {ROOM_PART, *(_source_keys(source)), *(k for r in receivers for k in _receiver_keys(r))}
    return Fingerprint(tuple(FingerprintPart(key, _digest(room, key)) for key in sorted(keys)))


def stale_parts(room: Room, recorded: Fingerprint | None) -> tuple[str, ...]:
    """Keys of the parts that changed since ``recorded`` was taken, sorted; empty if none.

    A record without a fingerprint is not judged (nothing to compare with).
    """
    if recorded is None:
        return ()
    return tuple(p.key for p in recorded.parts if _digest(room, p.key) != p.digest)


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


def _digest(room: Room, key: str) -> str:
    state = _state(room, key)
    if state is None:
        return ABSENT
    text = json.dumps(_without_labels(state), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:_DIGEST_HEX_CHARS]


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
        return [to_json(channel), *_speakers(room, set(channel.speaker_ids))]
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


def _without_labels(value: JsonValue) -> JsonValue:
    if isinstance(value, dict):
        return {k: _without_labels(v) for k, v in value.items() if k not in _LABEL_KEYS}
    if isinstance(value, list):
        return [_without_labels(v) for v in value]
    return value
