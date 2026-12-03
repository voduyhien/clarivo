"""Points, angles and direction vectors in the room frame (ADR-0004, ADR-0014).

Axis convention (ADR-0004 supplement 2026-12-03): on the plan, x points right, y points up the
drawing and z points up (right-handed). Azimuth is measured from +x, counter-clockwise; elevation
is positive upwards and -90 deg is straight down. The UI converts for display.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

from clarivo.domain.errors import InvalidAngleError, InvalidDirectionError
from clarivo.domain.units import Length

FULL_TURN_DEG: Final = 360.0
HALF_TURN_DEG: Final = 180.0
QUARTER_TURN_DEG: Final = 90.0
# A stored direction must be a unit vector; construction normalises to within a few ulp, this
# only rejects vectors that were never normalised.
UNIT_NORM_TOLERANCE: Final = 1e-9
# Below this horizontal component (cos of ~89.99999994 deg) azimuth is numerical noise and the
# direction is treated as vertical.
VERTICAL_HORIZONTAL_COMPONENT: Final = 1e-12


def _normalise_deg(value_deg: float) -> float:
    if not math.isfinite(value_deg):
        msg = f"angle must be finite, got {value_deg!r}"
        raise InvalidAngleError(msg)
    wrapped = math.fmod(value_deg, FULL_TURN_DEG)
    if wrapped < 0.0:
        wrapped += FULL_TURN_DEG
    # A tiny negative value wraps to exactly 360.0 after rounding; -0.0 becomes 0.0.
    if wrapped >= FULL_TURN_DEG or wrapped == 0.0:
        return 0.0
    return wrapped


@dataclass(frozen=True, slots=True)
class Angle:
    """A planar angle in degrees, normalised to ``[0, 360)``.

    Create it with :meth:`from_deg` or :meth:`from_rad`, which normalise any finite value.

    Attributes:
        value_deg: The angle in degrees, ``0 <= value_deg < 360``.
    """

    value_deg: float

    def __post_init__(self) -> None:
        if not (math.isfinite(self.value_deg) and 0.0 <= self.value_deg < FULL_TURN_DEG):
            msg = f"angle must be normalised to [0, 360), got {self.value_deg!r}"
            raise InvalidAngleError(msg)

    @classmethod
    def from_deg(cls, value_deg: float) -> Angle:
        """Create an angle from any finite number of degrees."""
        return cls(_normalise_deg(value_deg))

    @classmethod
    def from_rad(cls, value_rad: float) -> Angle:
        """Create an angle from any finite number of radians."""
        return cls(_normalise_deg(math.degrees(value_rad)))

    @property
    def deg(self) -> float:
        """The angle in degrees, ``[0, 360)``."""
        return self.value_deg

    @property
    def signed_deg(self) -> float:
        """The angle in degrees, ``(-180, 180]``."""
        if self.value_deg > HALF_TURN_DEG:
            return self.value_deg - FULL_TURN_DEG
        return self.value_deg

    @property
    def rad(self) -> float:
        """The angle in radians, ``[0, 2*pi)``."""
        return math.radians(self.value_deg)

    def difference_deg(self, other: Angle) -> float:
        """Return the smallest signed rotation from ``other`` to ``self``, ``(-180, 180]`` deg."""
        return Angle.from_deg(self.value_deg - other.value_deg).signed_deg

    def is_close(self, other: Angle, tolerance_deg: float) -> bool:
        """Return True if the two angles differ by at most ``tolerance_deg``, across the wrap."""
        return abs(self.difference_deg(other)) <= tolerance_deg

    def __add__(self, other: Angle) -> Angle:
        return Angle.from_deg(self.value_deg + other.value_deg)

    def __sub__(self, other: Angle) -> Angle:
        return Angle.from_deg(self.value_deg - other.value_deg)


@dataclass(frozen=True, slots=True)
class Direction3D:
    """A dimensionless unit vector: aim of a loudspeaker or lobe, or where a person faces.

    Create it with :meth:`from_components` or :meth:`from_angles`, which normalise.

    Attributes:
        x: Component along +x (plan right).
        y: Component along +y (plan up).
        z: Component along +z (up).
    """

    x: float
    y: float
    z: float

    def __post_init__(self) -> None:
        if not all(math.isfinite(c) for c in (self.x, self.y, self.z)):
            msg = f"direction components must be finite, got {(self.x, self.y, self.z)!r}"
            raise InvalidDirectionError(msg)
        norm = math.hypot(self.x, self.y, self.z)
        if abs(norm - 1.0) > UNIT_NORM_TOLERANCE:
            msg = f"direction must be a unit vector, got norm {norm!r}"
            raise InvalidDirectionError(msg)

    @classmethod
    def from_components(cls, x: float, y: float, z: float) -> Direction3D:
        """Create a direction from any finite, non-zero vector (normalised here).

        Raises:
            InvalidDirectionError: If a component is not finite or the vector is zero.
        """
        if not all(math.isfinite(c) for c in (x, y, z)):
            msg = f"direction components must be finite, got {(x, y, z)!r}"
            raise InvalidDirectionError(msg)
        norm = math.hypot(x, y, z)
        if norm == 0.0:
            msg = "a zero vector has no direction"
            raise InvalidDirectionError(msg)
        return cls(x / norm, y / norm, z / norm)

    @classmethod
    def from_angles(cls, azimuth: Angle, elevation_deg: float) -> Direction3D:
        """Create a direction from azimuth (from +x, counter-clockwise) and elevation.

        Args:
            azimuth: Horizontal angle from +x, counter-clockwise seen from above.
            elevation_deg: Angle above the horizontal plane, ``-90..90`` (``-90`` = down).

        Raises:
            InvalidAngleError: If the elevation is not finite or outside ``-90..90``.
        """
        if not (math.isfinite(elevation_deg) and abs(elevation_deg) <= QUARTER_TURN_DEG):
            msg = f"elevation must be within -90..90 deg, got {elevation_deg!r}"
            raise InvalidAngleError(msg)
        elevation_rad = math.radians(elevation_deg)
        horizontal = math.cos(elevation_rad)
        return cls.from_components(
            horizontal * math.cos(azimuth.rad),
            horizontal * math.sin(azimuth.rad),
            math.sin(elevation_rad),
        )

    @property
    def azimuth(self) -> Angle:
        """Horizontal angle from +x, counter-clockwise; 0 deg for a vertical direction."""
        if math.hypot(self.x, self.y) < VERTICAL_HORIZONTAL_COMPONENT:
            return Angle.from_deg(0.0)
        return Angle.from_rad(math.atan2(self.y, self.x))

    @property
    def elevation_deg(self) -> float:
        """Angle above the horizontal plane in degrees, ``-90..90``."""
        return math.degrees(math.atan2(self.z, math.hypot(self.x, self.y)))

    def dot(self, other: Direction3D) -> float:
        """Return the dot product, i.e. the cosine of the angle between the two directions."""
        return self.x * other.x + self.y * other.y + self.z * other.z


@dataclass(frozen=True, slots=True)
class Point3D:
    """A point in the room frame, with coordinates as :class:`Length` (stored in metres).

    Attributes:
        x: Plan coordinate to the right.
        y: Plan coordinate up the drawing.
        z: Height above the room's zero level (absolute, not above the local floor).
    """

    x: Length
    y: Length
    z: Length

    def _delta_m(self, other: Point3D) -> tuple[float, float, float]:
        return (
            other.x.value_m - self.x.value_m,
            other.y.value_m - self.y.value_m,
            other.z.value_m - self.z.value_m,
        )

    def distance_to(self, other: Point3D) -> Length:
        """Return the straight-line 3D distance to another point."""
        return Length.from_m(math.hypot(*self._delta_m(other)))

    def direction_to(self, other: Point3D) -> Direction3D:
        """Return the unit direction from this point towards ``other``.

        Raises:
            InvalidDirectionError: If the two points coincide.
        """
        return Direction3D.from_components(*self._delta_m(other))
