"""Property tests for sloped floor regions (ADR-0014)."""

import uuid

from hypothesis import given
from hypothesis import strategies as st

from clarivo.domain.floor import FloorRegionId, SlopedFloorRegion
from clarivo.domain.plan import Point2D, Polygon2D
from clarivo.domain.units import Length

sizes_m = st.floats(min_value=1.0, max_value=40.0)
heights_m = st.floats(min_value=-2.0, max_value=5.0)
unit = st.floats(min_value=0.0, max_value=1.0)

# Interpolation on values of a few metres: a few ulp of 10 m; 1e-9 m is far below anything drawn.
HEIGHT_TOLERANCE_M = 1e-9


def _slope(width_m: float, depth_m: float, low_m: float, high_m: float) -> SlopedFloorRegion:
    outline = Polygon2D(
        (
            Point2D.from_m(0, 0),
            Point2D.from_m(width_m, 0),
            Point2D.from_m(width_m, depth_m),
            Point2D.from_m(0, depth_m),
        )
    )
    return SlopedFloorRegion(
        FloorRegionId(uuid.uuid4()),
        "slope",
        outline,
        0,
        2,
        Length.from_m(low_m),
        Length.from_m(high_m),
    )


# (width_m, depth_m, low_m, high_m) of a rectangular slope rising from edge 0 to edge 2.
slope_params = st.tuples(sizes_m, sizes_m, heights_m, heights_m)
SlopeParams = tuple[float, float, float, float]


@given(slope_params, unit, unit)
def test_height_stays_between_edge_heights(params: SlopeParams, u: float, v: float) -> None:
    width_m, depth_m, low_m, high_m = params
    region = _slope(width_m, depth_m, low_m, high_m)

    height_m = region.height_at(Point2D.from_m(u * width_m, v * depth_m)).value_m

    assert min(low_m, high_m) - HEIGHT_TOLERANCE_M <= height_m
    assert height_m <= max(low_m, high_m) + HEIGHT_TOLERANCE_M


@given(slope_params, unit, unit, unit)
def test_height_is_continuous(params: SlopeParams, u: float, v: float, w: float) -> None:
    width_m, depth_m, low_m, high_m = params
    region = _slope(width_m, depth_m, low_m, high_m)
    a = Point2D.from_m(u * width_m, v * depth_m)
    b = Point2D.from_m(u * width_m, w * depth_m)

    change_m = abs(region.height_at(a).value_m - region.height_at(b).value_m)

    # Lipschitz: height changes by at most |rise| / run per metre walked.
    gradient = abs(high_m - low_m) / depth_m
    assert change_m <= gradient * a.distance_to(b).value_m + HEIGHT_TOLERANCE_M
