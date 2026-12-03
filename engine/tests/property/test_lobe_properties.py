"""Property tests for the simplified lobe coverage cone."""

import uuid

from hypothesis import given
from hypothesis import strategies as st

from clarivo.domain.devices import Lobe, LobeId
from clarivo.domain.plan import Point2D
from clarivo.domain.units import Length

widths_deg = st.floats(min_value=1.0, max_value=170.0)
heights_m = st.floats(min_value=0.0, max_value=12.0)


def _lobe(width_deg: float) -> Lobe:
    return Lobe(LobeId(uuid.uuid4()), "lobe", Point2D.from_m(0, 0), width_deg)


@given(widths_deg, widths_deg, heights_m, heights_m)
def test_wider_beam_never_covers_less(
    width_a: float, width_b: float, array_m: float, target_m: float
) -> None:
    narrow, wide = sorted((width_a, width_b))
    array = Length.from_m(array_m)
    target = Length.from_m(target_m)

    assert _lobe(narrow).coverage_radius(array, target) <= _lobe(wide).coverage_radius(
        array, target
    )


@given(widths_deg, heights_m, heights_m, heights_m)
def test_lower_target_never_covers_less(
    width_deg: float, array_m: float, target_a: float, target_b: float
) -> None:
    low, high = sorted((target_a, target_b))
    lobe = _lobe(width_deg)
    array = Length.from_m(array_m)

    assert lobe.coverage_radius(array, Length.from_m(high)) <= lobe.coverage_radius(
        array, Length.from_m(low)
    )
