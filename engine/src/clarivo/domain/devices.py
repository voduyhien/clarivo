"""Loudspeakers, MXA920 ceiling arrays and their fixed lobes (ADR-0009, ADR-0014).

Loudspeakers and arrays store **absolute** heights (each device has its own, which covers stepped
ceilings and wall mounting). Lobe aim points store height **above the local floor**, like the
talkers they point at.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final, NewType
from uuid import UUID

from clarivo.domain.errors import InvalidAngleError, InvalidLayoutError
from clarivo.domain.floor import FloorPlan
from clarivo.domain.geometry import Angle, Direction3D, Point3D
from clarivo.domain.heights import SEATED_MOUTH_HEIGHT, require_above_floor
from clarivo.domain.plan import Point2D
from clarivo.domain.units import Length

SpeakerId = NewType("SpeakerId", UUID)
MicArrayId = NewType("MicArrayId", UUID)
LobeId = NewType("LobeId", UUID)

# Shure MXA920 in Steerable Coverage: at most 8 fixed lobes per array (ADR-0009).
MXA920_MAX_LOBES: Final = 8
# A beam narrower than 0 or as wide as a half-space has no meaning for a ceiling array.
MAX_BEAM_WIDTH_DEG: Final = 180.0


@dataclass(frozen=True, slots=True)
class Speaker:
    """A loudspeaker. Its zone membership is held by the output channel that feeds it.

    Attributes:
        id: Stable identifier.
        name: Name shown to the engineer.
        position: Absolute position (height above the room's zero level).
        aim: Pointing direction (azimuth and tilt).
        model: Optional model name, for the report.
    """

    id: SpeakerId
    name: str
    position: Point3D
    aim: Direction3D
    model: str | None = None


@dataclass(frozen=True, slots=True)
class Lobe:
    """A fixed MXA920 pickup lobe in Steerable Coverage; one Dante output each (ADR-0009).

    Coverage is simplified to a cone from the array with full opening ``beam_width_deg``. It is
    used only to group talkers and warn about uncovered talker seats; the real pickup is measured
    (matrix M). The named Shure width settings are TO VERIFY in Phase 1.

    Attributes:
        id: Stable identifier.
        name: Name shown to the engineer.
        aim_point: Where the lobe points, on the plan.
        beam_width_deg: Full opening angle of the coverage cone, ``0 < w < 180``.
        aim_height_above_floor: Height of the aim point above the local floor.
    """

    id: LobeId
    name: str
    aim_point: Point2D
    beam_width_deg: float
    aim_height_above_floor: Length = SEATED_MOUTH_HEIGHT

    def __post_init__(self) -> None:
        width = self.beam_width_deg
        if not (math.isfinite(width) and 0.0 < width < MAX_BEAM_WIDTH_DEG):
            msg = f"beam_width_deg must be in (0, {MAX_BEAM_WIDTH_DEG}), got {width!r}"
            raise InvalidAngleError(msg)
        require_above_floor(self.aim_height_above_floor, "aim_height_above_floor")

    def aim_point_3d(self, floor: FloorPlan) -> Point3D:
        """Return the absolute aim point, on top of the floor at the aim position."""
        z = floor.floor_height_at(self.aim_point) + self.aim_height_above_floor
        return Point3D(self.aim_point.x, self.aim_point.y, z)

    def coverage_radius(self, array_height: Length, target_height: Length) -> Length:
        """Return the cone radius at ``target_height`` for an array at ``array_height``.

        ``radius = (array_height - target_height) * tan(beam_width / 2)``; zero if the target is
        at or above the array.
        """
        drop_m = array_height.value_m - target_height.value_m
        if drop_m <= 0.0:
            return Length.zero()
        return Length.from_m(drop_m * math.tan(math.radians(self.beam_width_deg / 2)))


@dataclass(frozen=True, slots=True)
class MicArray:
    """An MXA920 ceiling array in Steerable Coverage with up to 8 lobes (ADR-0009).

    Attributes:
        id: Stable identifier.
        name: Name shown to the engineer.
        position: Absolute position of the array centre.
        rotation: Orientation of the array on the plan.
        lobes: Its lobes; at most :data:`MXA920_MAX_LOBES`, unique ids.
    """

    id: MicArrayId
    name: str
    position: Point3D
    rotation: Angle
    lobes: tuple[Lobe, ...] = ()

    def __post_init__(self) -> None:
        if len(self.lobes) > MXA920_MAX_LOBES:
            msg = f"an MXA920 has at most {MXA920_MAX_LOBES} lobes, got {len(self.lobes)}"
            raise InvalidLayoutError(msg)
        if len({lobe.id for lobe in self.lobes}) != len(self.lobes):
            msg = f"array {self.name!r} lists the same lobe twice"
            raise InvalidLayoutError(msg)

    def with_lobe(self, lobe: Lobe) -> MicArray:
        """Return a new array with ``lobe`` added.

        Raises:
            InvalidLayoutError: If the array is full or already holds that lobe id.
        """
        return MicArray(self.id, self.name, self.position, self.rotation, (*self.lobes, lobe))

    def coverage_radius(self, lobe: Lobe, target_height: Length) -> Length:
        """Return ``lobe``'s coverage radius at ``target_height`` from this array's height."""
        return lobe.coverage_radius(self.position.z, target_height)
