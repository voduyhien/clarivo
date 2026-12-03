"""Unit tests for Angle, Direction3D and Point3D with known answers.

Axis convention (ADR-0004 supplement): plan x to the right, y up the drawing, z up (right-handed).
Azimuth from +x, counter-clockwise; elevation positive upwards, -90 deg = straight down.
"""

import math

import pytest
from tolerances import ROUNDING_TOLERANCE

from clarivo.domain.errors import InvalidAngleError, InvalidDirectionError
from clarivo.domain.geometry import Angle, Direction3D, Point3D
from clarivo.domain.units import Length

# cos(pi/2) in float64 is ~6.1e-17, not 0; components of axis-aligned directions are compared
# with this absolute tolerance.
AXIS_COMPONENT_TOLERANCE = 1e-15


def _point(x_m: float, y_m: float, z_m: float) -> Point3D:
    return Point3D(Length.from_m(x_m), Length.from_m(y_m), Length.from_m(z_m))


class TestAngle:
    @pytest.mark.parametrize(
        ("value_deg", "expected_deg"),
        [(-90.0, 270.0), (360.0, 0.0), (720.5, 0.5), (0.0, 0.0), (-0.0, 0.0), (-1e-20, 0.0)],
    )
    def test_from_deg_normalises_to_0_360(self, value_deg: float, expected_deg: float) -> None:
        angle = Angle.from_deg(value_deg)

        assert angle.deg == expected_deg
        assert math.copysign(1.0, angle.deg) == 1.0  # never -0.0

    @pytest.mark.parametrize(
        ("value_deg", "expected_signed_deg"), [(270.0, -90.0), (180.0, 180.0), (90.0, 90.0)]
    )
    def test_signed_deg_in_minus_180_to_180(
        self, value_deg: float, expected_signed_deg: float
    ) -> None:
        assert Angle.from_deg(value_deg).signed_deg == expected_signed_deg

    def test_radians(self) -> None:
        assert Angle.from_rad(math.pi).deg == 180.0
        assert Angle.from_deg(90.0).rad == math.pi / 2

    def test_add_and_subtract_wrap(self) -> None:
        assert (Angle.from_deg(350.0) + Angle.from_deg(20.0)).deg == pytest.approx(
            10.0, abs=ROUNDING_TOLERANCE
        )
        assert (Angle.from_deg(10.0) - Angle.from_deg(20.0)).deg == pytest.approx(
            350.0, abs=ROUNDING_TOLERANCE
        )

    def test_difference_is_smallest_signed(self) -> None:
        assert Angle.from_deg(10.0).difference_deg(Angle.from_deg(350.0)) == pytest.approx(
            20.0, abs=ROUNDING_TOLERANCE
        )
        assert Angle.from_deg(350.0).difference_deg(Angle.from_deg(10.0)) == pytest.approx(
            -20.0, abs=ROUNDING_TOLERANCE
        )

    def test_is_close_across_wrap(self) -> None:
        assert Angle.from_deg(359.9999).is_close(Angle.from_deg(0.0001), tolerance_deg=0.001)
        assert not Angle.from_deg(10.0).is_close(Angle.from_deg(11.0), tolerance_deg=0.5)

    @pytest.mark.parametrize("value_deg", [math.nan, math.inf])
    def test_rejects_non_finite(self, value_deg: float) -> None:
        with pytest.raises(InvalidAngleError):
            Angle.from_deg(value_deg)

    @pytest.mark.parametrize("value_deg", [-1.0, 360.0])
    def test_direct_construction_requires_normalised_value(self, value_deg: float) -> None:
        with pytest.raises(InvalidAngleError):
            Angle(value_deg)


class TestDirection3D:
    def test_azimuth_90_is_plus_y(self) -> None:
        direction = Direction3D.from_angles(Angle.from_deg(90.0), elevation_deg=0.0)

        assert direction.x == pytest.approx(0.0, abs=AXIS_COMPONENT_TOLERANCE)
        assert direction.y == pytest.approx(1.0, abs=ROUNDING_TOLERANCE)
        assert direction.z == pytest.approx(0.0, abs=AXIS_COMPONENT_TOLERANCE)

    def test_elevation_minus_90_is_straight_down(self) -> None:
        direction = Direction3D.from_angles(Angle.from_deg(0.0), elevation_deg=-90.0)

        assert direction.x == pytest.approx(0.0, abs=AXIS_COMPONENT_TOLERANCE)
        assert direction.y == pytest.approx(0.0, abs=AXIS_COMPONENT_TOLERANCE)
        assert direction.z == -1.0

    def test_vertical_direction_reports_zero_azimuth(self) -> None:
        direction = Direction3D.from_components(0.0, 0.0, 2.0)

        assert direction.azimuth.deg == 0.0
        assert direction.elevation_deg == 90.0

    def test_from_components_normalises(self) -> None:
        direction = Direction3D.from_components(3.0, 4.0, 0.0)

        assert (direction.x, direction.y, direction.z) == pytest.approx(
            (0.6, 0.8, 0.0), abs=ROUNDING_TOLERANCE
        )
        assert direction.azimuth.deg == pytest.approx(
            math.degrees(math.atan2(4.0, 3.0)), abs=ROUNDING_TOLERANCE
        )

    def test_dot(self) -> None:
        east = Direction3D.from_components(1.0, 0.0, 0.0)
        north = Direction3D.from_components(0.0, 1.0, 0.0)

        assert east.dot(north) == 0.0
        assert east.dot(east) == 1.0

    def test_rejects_zero_vector(self) -> None:
        with pytest.raises(InvalidDirectionError):
            Direction3D.from_components(0.0, 0.0, 0.0)

    def test_rejects_non_finite_components(self) -> None:
        with pytest.raises(InvalidDirectionError):
            Direction3D.from_components(math.inf, 0.0, 0.0)

    def test_rejects_non_finite_direct_construction(self) -> None:
        with pytest.raises(InvalidDirectionError):
            Direction3D(math.nan, 0.0, 0.0)

    def test_rejects_non_unit_direct_construction(self) -> None:
        with pytest.raises(InvalidDirectionError):
            Direction3D(1.0, 1.0, 0.0)

    @pytest.mark.parametrize("elevation_deg", [91.0, -90.5, math.nan])
    def test_rejects_elevation_outside_plus_minus_90(self, elevation_deg: float) -> None:
        with pytest.raises(InvalidAngleError):
            Direction3D.from_angles(Angle.from_deg(0.0), elevation_deg=elevation_deg)


class TestPoint3D:
    def test_three_four_five(self) -> None:
        assert _point(0.0, 0.0, 0.0).distance_to(_point(3.0, 4.0, 0.0)) == Length.from_m(5.0)

    def test_distance_in_3d(self) -> None:
        # sqrt(1 + 4 + 4) = 3 exactly.
        assert _point(1.0, 1.0, 1.0).distance_to(_point(2.0, 3.0, 3.0)) == Length.from_m(3.0)

    def test_direction_to(self) -> None:
        ceiling = _point(2.0, 2.0, 3.0)
        ear = _point(2.0, 2.0, 1.2)

        direction = ceiling.direction_to(ear)

        assert direction.elevation_deg == -90.0

    def test_direction_to_same_point_is_an_error(self) -> None:
        point = _point(1.0, 2.0, 3.0)

        with pytest.raises(InvalidDirectionError):
            point.direction_to(point)
