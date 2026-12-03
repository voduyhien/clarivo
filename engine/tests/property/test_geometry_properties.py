"""Property tests for Point3D, Angle and Direction3D (no numpy in domain: pure math)."""

import math

from hypothesis import assume, given
from hypothesis import strategies as st

from clarivo.domain.geometry import Angle, Direction3D, Point3D
from clarivo.domain.units import Length

# ±1000 m covers any room by a wide margin; subnormals are physically meaningless.
coordinates_m = st.floats(
    min_value=-1000.0,
    max_value=1000.0,
    allow_nan=False,
    allow_infinity=False,
    allow_subnormal=False,
)
points = st.builds(
    lambda x, y, z: Point3D(Length.from_m(x), Length.from_m(y), Length.from_m(z)),
    coordinates_m,
    coordinates_m,
    coordinates_m,
)
angles_deg = st.floats(min_value=-1e4, max_value=1e4, allow_nan=False, allow_infinity=False)
# Away from the poles, where azimuth becomes ill-conditioned (undefined at exactly ±90 deg).
elevations_deg = st.floats(min_value=-89.9, max_value=89.9)

# Bound for the triangle inequality, in ulp of the largest coordinate magnitude M.
# Each coordinate difference rounds by <= 1/2 ulp(M) (sqrt(3)/2 ulp(M) in the norm); each
# distance is <= 2*sqrt(3)*M, so hypot's own rounding is <= 4 ulp(M): about 5 ulp(M) per distance.
# Three distances plus the final sum (<= 7M, i.e. <= 8 ulp(M) / 2) gives ~19 ulp(M); use 32.
TRIANGLE_TOLERANCE_ULP = 32
# |x| <= 1e4 deg, so x + 360k rounds by ~ulp(2e4) ~ 4e-12 deg; 1e-9 deg leaves a wide margin.
ANGLE_WRAP_TOLERANCE_DEG = 1e-9
# sin/cos then atan2 round trip: errors of a few ulp of 1 rad, i.e. ~1e-14 deg.
DIRECTION_ROUND_TRIP_TOLERANCE_DEG = 1e-9
# Normalising divides each component by hypot; the norm of the result is 1 within a few ulp.
UNIT_NORM_TOLERANCE = 1e-12


def _max_abs_coordinate_m(*pts: Point3D) -> float:
    return max(abs(c.value_m) for p in pts for c in (p.x, p.y, p.z))


@given(points, points)
def test_distance_is_symmetric(a: Point3D, b: Point3D) -> None:
    # a - b is exactly -(b - a) in IEEE arithmetic and hypot ignores signs: exact equality.
    assert a.distance_to(b) == b.distance_to(a)


@given(points, points)
def test_distance_is_non_negative(a: Point3D, b: Point3D) -> None:
    assert a.distance_to(b).value_m >= 0.0


@given(points)
def test_distance_to_self_is_zero(a: Point3D) -> None:
    assert a.distance_to(a) == Length.zero()


@given(points, points, points)
def test_triangle_inequality(a: Point3D, b: Point3D, c: Point3D) -> None:
    scale = math.ulp(max(_max_abs_coordinate_m(a, b, c), 1.0))
    via_b = a.distance_to(b).value_m + b.distance_to(c).value_m

    assert a.distance_to(c).value_m <= via_b + TRIANGLE_TOLERANCE_ULP * scale


@given(angles_deg)
def test_angle_is_normalised(value_deg: float) -> None:
    assert 0.0 <= Angle.from_deg(value_deg).deg < 360.0


@given(angles_deg, st.integers(min_value=-3, max_value=3))
def test_full_turns_do_not_change_angle(value_deg: float, turns: int) -> None:
    shifted = Angle.from_deg(value_deg + 360.0 * turns)

    assert shifted.is_close(Angle.from_deg(value_deg), ANGLE_WRAP_TOLERANCE_DEG)


@given(angles_deg, elevations_deg)
def test_direction_angles_round_trip(azimuth_deg: float, elevation_deg: float) -> None:
    azimuth = Angle.from_deg(azimuth_deg)

    direction = Direction3D.from_angles(azimuth, elevation_deg=elevation_deg)

    assert direction.azimuth.is_close(azimuth, DIRECTION_ROUND_TRIP_TOLERANCE_DEG)
    assert abs(direction.elevation_deg - elevation_deg) <= DIRECTION_ROUND_TRIP_TOLERANCE_DEG
    norm = math.hypot(direction.x, direction.y, direction.z)
    assert abs(norm - 1.0) <= UNIT_NORM_TOLERANCE


@given(points, points)
def test_direction_to_points_along_the_segment(a: Point3D, b: Point3D) -> None:
    distance_m = a.distance_to(b).value_m
    assume(distance_m > 1e-6)  # well-conditioned: far above coordinate rounding (~1e-13 m)

    direction = a.direction_to(b)

    expected = (
        (b.x.value_m - a.x.value_m) / distance_m,
        (b.y.value_m - a.y.value_m) / distance_m,
        (b.z.value_m - a.z.value_m) / distance_m,
    )
    # Coordinate rounding (<= ulp(1000 m) ~ 1.1e-13 m) over a >= 1e-6 m segment: < 1e-6.
    for got, want in zip((direction.x, direction.y, direction.z), expected, strict=True):
        assert abs(got - want) <= 1e-6
