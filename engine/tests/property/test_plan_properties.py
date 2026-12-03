"""Property tests for plan geometry (pure math, no numpy)."""

from hypothesis import given
from hypothesis import strategies as st

from clarivo.domain.geometry import Angle
from clarivo.domain.plan import Point2D, Polygon2D, Pose2D
from clarivo.domain.units import Length

# Rooms are tens of metres; ±100 m with sizes 0.1..50 m covers every realistic drawing.
coords_m = st.floats(min_value=-100.0, max_value=100.0, allow_nan=False, allow_subnormal=False)
sizes_m = st.floats(min_value=0.1, max_value=50.0)
angles_deg = st.floats(min_value=-720.0, max_value=720.0)
poses = st.builds(
    lambda x, y, a: Pose2D(Point2D.from_m(x, y), Angle.from_deg(a)), coords_m, coords_m, angles_deg
)

# Rigid transforms go through sin/cos; on coordinates up to ~200 m the error is a few ulp
# (ulp(200) ~ 2.8e-14 m), so 1e-9 m is a wide, physically irrelevant margin.
COORD_TOLERANCE_M = 1e-9
# Area of a 50 x 50 m rectangle after rotation: relative error of a few ulp; 1e-9 relative is wide.
AREA_RELATIVE_TOLERANCE = 1e-9


@given(poses, coords_m, coords_m)
def test_pose_inverse_round_trip(pose: Pose2D, x_m: float, y_m: float) -> None:
    point = Point2D.from_m(x_m, y_m)

    back = pose.inverse().apply(pose.apply(point))

    assert back.distance_to(point).value_m <= COORD_TOLERANCE_M


@given(poses, coords_m, coords_m, coords_m, coords_m)
def test_pose_preserves_distance(
    pose: Pose2D, ax_m: float, ay_m: float, bx_m: float, by_m: float
) -> None:
    a = Point2D.from_m(ax_m, ay_m)
    b = Point2D.from_m(bx_m, by_m)

    moved = pose.apply(a).distance_to(pose.apply(b)).value_m

    assert abs(moved - a.distance_to(b).value_m) <= COORD_TOLERANCE_M


@given(sizes_m, sizes_m, poses)
def test_transform_preserves_area(width_m: float, depth_m: float, pose: Pose2D) -> None:
    rectangle = Polygon2D.rectangle(Length.from_m(width_m), Length.from_m(depth_m))

    moved = rectangle.transformed(pose)

    assert abs(moved.area_m2 - width_m * depth_m) <= AREA_RELATIVE_TOLERANCE * width_m * depth_m


@given(sizes_m, sizes_m, st.floats(-1.5, 1.5), st.floats(-1.5, 1.5))
def test_rectangle_contains_matches_bounds(
    width_m: float, depth_m: float, u: float, v: float
) -> None:
    rectangle = Polygon2D.rectangle(Length.from_m(width_m), Length.from_m(depth_m))
    point = Point2D.from_m(u * width_m / 2, v * depth_m / 2)

    # Exclude a thin band around the boundary, where "inside" depends on the 1e-9 m tolerance.
    if (
        abs(abs(u) - 1.0) * min(width_m, depth_m) < 1e-6
        or abs(abs(v) - 1.0) * min(width_m, depth_m) < 1e-6
    ):
        return
    assert rectangle.contains(point) is (abs(u) <= 1.0 and abs(v) <= 1.0)


@given(sizes_m, poses)
def test_polygon_overlaps_itself_and_not_a_far_copy(size_m: float, pose: Pose2D) -> None:
    square = Polygon2D.rectangle(Length.from_m(size_m), Length.from_m(size_m)).transformed(pose)
    far = square.transformed(Pose2D(Point2D.from_m(3 * size_m, 0.0), Angle.from_deg(0.0)))

    assert square.overlaps(square)
    assert not square.overlaps(far)
