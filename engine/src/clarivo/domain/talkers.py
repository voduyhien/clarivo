"""Talker groups: which lobe picks up which speaking seat (ADR-0009, ADR-0015).

Lobe coverage is simplified to a cone from the array (see :class:`~clarivo.domain.devices.Lobe`).
A talker is covered by a lobe if, on the plan, its mouth lies within the cone radius at mouth
height around the lobe's aim point. The real pickup is measured (matrix M); this geometric
assignment only groups talkers and warns about talkers no lobe hears.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Final

from clarivo.domain.devices import Lobe, LobeId, MicArray, MicArrayId
from clarivo.domain.geometry import Point3D
from clarivo.domain.people import SeatId, SeatRole, TalkerPositionId
from clarivo.domain.plan import Point2D
from clarivo.domain.room import Room
from clarivo.domain.units import Length

# A group whose seats spread wider than this gets a second representative talker position
# (task 0.4 defaults, approved by Hiển).
TALKER_GROUP_SECOND_POSITION_SPREAD: Final = Length.from_m(1.5)


@dataclass(frozen=True, slots=True)
class TalkerGroup:
    """The speaking seats one lobe picks up.

    Attributes:
        mic_array_id: Array of the lobe.
        lobe_id: The lobe.
        seat_ids: Seats in the group, in room order.
        representative_seat_ids: Seats where the talker simulator is placed: the seat nearest the
            aim point, plus the farthest one if the group spreads wider than
            :data:`TALKER_GROUP_SECOND_POSITION_SPREAD`.
    """

    mic_array_id: MicArrayId
    lobe_id: LobeId
    seat_ids: tuple[SeatId, ...]
    representative_seat_ids: tuple[SeatId, ...]


@dataclass(frozen=True, slots=True)
class TalkerAssignment:
    """Result of :func:`talker_groups`.

    Attributes:
        groups: One group per lobe that covers at least one speaking seat, in lobe order.
        uncovered_seat_ids: Speaking seats no lobe covers.
        uncovered_talker_position_ids: Explicit talker positions no lobe covers.
    """

    groups: tuple[TalkerGroup, ...]
    uncovered_seat_ids: tuple[SeatId, ...]
    uncovered_talker_position_ids: tuple[TalkerPositionId, ...]


def covering_lobe(room: Room, mouth: Point3D) -> tuple[MicArray, Lobe] | None:
    """Return the lobe that covers a mouth position, or None.

    If several lobes cover it, the one with the nearest aim point wins (ties: first in room
    order).
    """
    mouth_2d = Point2D(mouth.x, mouth.y)
    best: tuple[float, MicArray, Lobe] | None = None
    for array, lobe in room.lobes:
        distance_m = mouth_2d.distance_to(lobe.aim_point).value_m
        radius_m = array.coverage_radius(lobe, mouth.z).value_m
        if distance_m <= radius_m and (best is None or distance_m < best[0]):
            best = (distance_m, array, lobe)
    return None if best is None else (best[1], best[2])


def talker_groups(room: Room) -> TalkerAssignment:
    """Group the room's SPEAK_AND_LISTEN seats by the lobe that covers them.

    Also lists the speaking seats and explicit talker positions that no lobe covers.
    """
    members: dict[LobeId, list[int]] = {}
    uncovered_seats: list[SeatId] = []
    for index, seat in enumerate(room.seats):
        if seat.role is not SeatRole.SPEAK_AND_LISTEN:
            continue
        found = covering_lobe(room, seat.mouth_point(room.floor))
        if found is None:
            uncovered_seats.append(seat.id)
        else:
            members.setdefault(found[1].id, []).append(index)
    groups = tuple(
        _group(room, array, lobe, members[lobe.id])
        for array, lobe in room.lobes
        if lobe.id in members
    )
    uncovered_talkers = tuple(
        talker.id
        for talker in room.talker_positions
        if covering_lobe(room, talker.mouth_point(room.floor)) is None
    )
    return TalkerAssignment(groups, tuple(uncovered_seats), uncovered_talkers)


def _group(room: Room, array: MicArray, lobe: Lobe, indices: list[int]) -> TalkerGroup:
    seats = [room.seats[i] for i in indices]
    by_distance = sorted(seats, key=lambda s: s.position.distance_to(lobe.aim_point).value_m)
    representatives = [by_distance[0].id]
    spread_m = max(
        (a.position.distance_to(b.position).value_m for a, b in itertools.combinations(seats, 2)),
        default=0.0,
    )
    if spread_m > TALKER_GROUP_SECOND_POSITION_SPREAD.value_m:
        representatives.append(by_distance[-1].id)
    return TalkerGroup(array.id, lobe.id, tuple(seat.id for seat in seats), tuple(representatives))
