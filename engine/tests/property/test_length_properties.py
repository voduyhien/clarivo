"""Property tests for Length conversions and formatting (ADR-0004).

Tolerance basis (measured on 200 000 random values before implementation): one round trip
m -> ft -> m or m -> ft-in -> m errs by at most 1 ulp, and 50 round trips never drift further.
Tests allow 2 ulp: two correctly rounded operations (1/2 ulp each) plus one ulp of margin.
"""

import math
import re
from fractions import Fraction

from hypothesis import given
from hypothesis import strategies as st

from clarivo.domain.units import INCHES_PER_FOOT, Length, LengthFormat, UnitSystem, format_length

ROUND_TRIP_TOLERANCE_ULP = 2
REPEATED_ROUND_TRIPS = 50

# ±1000 m covers any room by a wide margin. Subnormals are excluded: they are physically
# meaningless as lengths and lose relative precision in any division.
lengths_m = st.floats(
    min_value=-1000.0,
    max_value=1000.0,
    allow_nan=False,
    allow_infinity=False,
    allow_subnormal=False,
)
inch_denominators = st.sampled_from([1, 2, 4, 8, 16, 32, 64])

# International foot, exact by definition (1959 agreement); compared in exact arithmetic.
EXACT_METRES_PER_FOOT = Fraction(3048, 10000)

IMPERIAL_PATTERN = re.compile(r"^(-?)(\d+)' (\d+)(?:-(\d+)/(\d+))?\"$")


def _ft_round_trip(value_m: float) -> float:
    return Length.from_ft(Length.from_m(value_m).to_ft()).to_m()


def _ft_in_round_trip(value_m: float) -> float:
    feet_inches = Length.from_m(value_m).to_ft_in()
    return Length.from_ft_in(
        feet_inches.feet, feet_inches.inches, negative=feet_inches.negative
    ).to_m()


def _parse_imperial_inches(text: str) -> Fraction:
    """Test-only parser for the display format, returning exact inches."""
    match = IMPERIAL_PATTERN.match(text)
    assert match is not None, text
    sign, feet, whole, numerator, denominator = match.groups()
    inches = Fraction(int(feet) * INCHES_PER_FOOT + int(whole))
    if numerator is not None:
        inches += Fraction(int(numerator), int(denominator))
    return -inches if sign else inches


@given(lengths_m)
def test_feet_round_trip_within_two_ulp(value_m: float) -> None:
    assert abs(_ft_round_trip(value_m) - value_m) <= ROUND_TRIP_TOLERANCE_ULP * math.ulp(value_m)


@given(lengths_m)
def test_feet_inches_round_trip_within_two_ulp(value_m: float) -> None:
    # The integer-feet split loses relative precision for values below 1 m, so the bound is
    # taken on max(|x|, 1 m) — matches the measured worst case of 1 ulp.
    scale = math.ulp(max(abs(value_m), 1.0))

    assert abs(_ft_in_round_trip(value_m) - value_m) <= ROUND_TRIP_TOLERANCE_ULP * scale


@given(lengths_m)
def test_repeated_round_trips_do_not_accumulate_error(value_m: float) -> None:
    via_ft = value_m
    via_ft_in = value_m
    for _ in range(REPEATED_ROUND_TRIPS):
        via_ft = _ft_round_trip(via_ft)
        via_ft_in = _ft_in_round_trip(via_ft_in)

    assert abs(via_ft - value_m) <= ROUND_TRIP_TOLERANCE_ULP * math.ulp(value_m)
    scale = math.ulp(max(abs(value_m), 1.0))
    assert abs(via_ft_in - value_m) <= ROUND_TRIP_TOLERANCE_ULP * scale


@given(lengths_m)
def test_feet_inches_are_normalised(value_m: float) -> None:
    feet_inches = Length.from_m(value_m).to_ft_in()

    assert feet_inches.feet >= 0
    assert 0.0 <= feet_inches.inches < INCHES_PER_FOOT


@given(lengths_m, inch_denominators)
def test_imperial_display_is_within_half_a_step(value_m: float, denominator: int) -> None:
    text = format_length(
        Length.from_m(value_m), LengthFormat(UnitSystem.IMPERIAL, inch_denominator=denominator)
    )

    shown_inches = _parse_imperial_inches(text)
    true_inches = Fraction(value_m) / EXACT_METRES_PER_FOOT * INCHES_PER_FOOT
    # Half a display step, plus 1e-9 inch for float rounding of |x| / 0.3048 * 12
    # (at 1000 m that is ~39 370 in, whose ulp is ~7e-12 in).
    tolerance = Fraction(1, 2 * denominator) + Fraction(1, 10**9)
    assert abs(shown_inches - true_inches) <= tolerance


@given(lengths_m, lengths_m)
def test_add_then_subtract_recovers_value(a_m: float, b_m: float) -> None:
    a = Length.from_m(a_m)
    b = Length.from_m(b_m)

    # Each of the two operations rounds by 1/2 ulp of an intermediate up to 2000 m.
    tolerance = Length.from_m(2 * math.ulp(2000.0))
    assert ((a + b) - b).is_close(a, tolerance)


@given(lengths_m, lengths_m)
def test_ordering_matches_metres(a_m: float, b_m: float) -> None:
    assert (Length.from_m(a_m) < Length.from_m(b_m)) == (a_m < b_m)
