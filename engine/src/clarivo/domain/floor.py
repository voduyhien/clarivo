"""Floor regions with their own height: stages, steps and sloped floors (ADR-0014).

Seats, talkers and measurement points store their height above the local floor; their absolute
height is ``floor_height_at(position) + height_above_floor``. Outside every region the floor is
at 0. Regions must not overlap (checked by room validation); sharing an edge is allowed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Final, NewType
from uuid import UUID

from clarivo.domain.errors import InvalidGeometryError
from clarivo.domain.plan import Point2D, Polygon2D
from clarivo.domain.units import Length

FloorRegionId = NewType("FloorRegionId", UUID)

# The two edges of a sloped region must be parallel; a drawing within 1 deg is accepted.
SLOPE_EDGE_PARALLEL_TOLERANCE_DEG: Final = 1.0


class FloorKind(Enum):
    """How the floor height varies inside a region."""

    FLAT = "flat"  # PHẲNG: one height (stage, step, platform)
    SLOPED = "sloped"  # DỐC: linear between two parallel edges


@dataclass(frozen=True, slots=True)
class FlatFloorRegion:
    """A region with one floor height, e.g. a stage or one step of a tiered hall.

    Attributes:
        id: Stable identifier.
        name: Name shown to the engineer.
        outline: Region outline on the plan.
        height: Floor height relative to the room's zero level.
    """

    id: FloorRegionId
    name: str
    outline: Polygon2D
    height: Length

    @property
    def kind(self) -> FloorKind:
        """Always :attr:`FloorKind.FLAT`."""
        return FloorKind.FLAT

    def height_at(self, point: Point2D) -> Length:
        """Return the floor height at ``point`` (constant)."""
        return self.height


def _cross_m2(a: Point2D, b: Point2D, point: Point2D) -> float:
    return (b.x.value_m - a.x.value_m) * (point.y.value_m - a.y.value_m) - (
        b.y.value_m - a.y.value_m
    ) * (point.x.value_m - a.x.value_m)


@dataclass(frozen=True, slots=True)
class SlopedFloorRegion:
    """A region whose height varies linearly between two parallel edges (ADR-0014).

    Height at a point = ``low_height + (high_height - low_height) * t``, where ``t`` is the
    perpendicular distance from the low edge's line divided by the distance between the two
    edges, clamped to ``[0, 1]``.

    Attributes:
        id: Stable identifier.
        name: Name shown to the engineer.
        outline: Region outline on the plan.
        low_edge_index: Index of the edge at ``low_height`` (edge ``i`` = vertex ``i`` to ``i+1``).
        high_edge_index: Index of the edge at ``high_height``; parallel to the low edge.
        low_height: Floor height along the low edge.
        high_height: Floor height along the high edge (may be below ``low_height``).
    """

    id: FloorRegionId
    name: str
    outline: Polygon2D
    low_edge_index: int
    high_edge_index: int
    low_height: Length
    high_height: Length

    def __post_init__(self) -> None:
        edge_count = len(self.outline.edges)
        for index in (self.low_edge_index, self.high_edge_index):
            if not 0 <= index < edge_count:
                msg = f"edge index {index} out of range 0..{edge_count - 1}"
                raise InvalidGeometryError(msg)
        if self.low_edge_index == self.high_edge_index:
            msg = "low and high edges of a sloped region must differ"
            raise InvalidGeometryError(msg)
        low_a, low_b = self.outline.edges[self.low_edge_index]
        high_a, high_b = self.outline.edges[self.high_edge_index]
        cross = (low_b.x.value_m - low_a.x.value_m) * (high_b.y.value_m - high_a.y.value_m) - (
            low_b.y.value_m - low_a.y.value_m
        ) * (high_b.x.value_m - high_a.x.value_m)
        sin_angle = abs(cross) / (
            low_a.distance_to(low_b).value_m * high_a.distance_to(high_b).value_m
        )
        if sin_angle > math.sin(math.radians(SLOPE_EDGE_PARALLEL_TOLERANCE_DEG)):
            msg = (
                f"sloped region edges {self.low_edge_index} and {self.high_edge_index} are not "
                f"parallel within {SLOPE_EDGE_PARALLEL_TOLERANCE_DEG} deg"
            )
            raise InvalidGeometryError(msg)

    @property
    def kind(self) -> FloorKind:
        """Always :attr:`FloorKind.SLOPED`."""
        return FloorKind.SLOPED

    def height_at(self, point: Point2D) -> Length:
        """Return the interpolated floor height at ``point``."""
        low_a, low_b = self.outline.edges[self.low_edge_index]
        high_a, high_b = self.outline.edges[self.high_edge_index]
        high_mid = Point2D.from_m(
            (high_a.x.value_m + high_b.x.value_m) / 2, (high_a.y.value_m + high_b.y.value_m) / 2
        )
        # Signed perpendicular distances from the low edge's line, scaled by its length (which
        # cancels in the ratio); the high edge lies on the positive side by construction.
        run = _cross_m2(low_a, low_b, high_mid)
        t = min(1.0, max(0.0, _cross_m2(low_a, low_b, point) / run))
        rise_m = self.high_height.value_m - self.low_height.value_m
        return Length.from_m(self.low_height.value_m + rise_m * t)


FloorRegion = FlatFloorRegion | SlopedFloorRegion


@dataclass(frozen=True, slots=True)
class FloorPlan:
    """All floor regions of a room.

    Attributes:
        regions: The regions; they must not overlap (see :meth:`overlapping_pairs`).
    """

    regions: tuple[FloorRegion, ...] = ()

    def floor_height_at(self, point: Point2D) -> Length:
        """Return the floor height at ``point``.

        Outside every region the floor is at 0. On an edge shared by two regions the higher one
        wins (a person stands on top of the step).
        """
        heights = [r.height_at(point) for r in self.regions if r.outline.contains(point)]
        return max(heights, default=Length.zero())

    def overlapping_pairs(self) -> tuple[tuple[FloorRegionId, FloorRegionId], ...]:
        """Return the id pairs of regions whose interiors overlap (sharing an edge is fine)."""
        regions = self.regions
        return tuple(
            (regions[i].id, regions[j].id)
            for i in range(len(regions))
            for j in range(i + 1, len(regions))
            if regions[i].outline.overlaps(regions[j].outline)
        )

    def with_region(self, region: FloorRegion) -> FloorPlan:
        """Return a new plan with ``region`` added."""
        return FloorPlan((*self.regions, region))
