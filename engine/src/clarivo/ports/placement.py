"""Where the engineer puts the M23 measurement mic and the talker simulator (task 2.6).

The same values name a placement request to the operator (``ports.operator``) and the receiver of
a measured path (``ports.measurement_store``).
"""

from __future__ import annotations

from dataclasses import dataclass

from clarivo.domain.people import MeasurementPointId, SeatId, TalkerPositionId


@dataclass(frozen=True, slots=True)
class MicAtSeat:
    """The M23 at a seat's ear point."""

    seat_id: SeatId


@dataclass(frozen=True, slots=True)
class MicAtPoint:
    """The M23 at a measurement point (ADR-0011)."""

    point_id: MeasurementPointId


@dataclass(frozen=True, slots=True)
class MicAtTalkerReference:
    """The M23 1 m in front of the talker simulator, on its axis (talker reference, ADR-0010)."""

    talker_id: TalkerPositionId


@dataclass(frozen=True, slots=True)
class TalkerAt:
    """The talker simulator at a talker position, facing along the position's ``facing``."""

    talker_id: TalkerPositionId


MicPlacement = MicAtSeat | MicAtPoint | MicAtTalkerReference
Placement = MicPlacement | TalkerAt
