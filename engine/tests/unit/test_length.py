"""Unit tests for Length, FeetInches and length formatting (ADR-0004), with known answers."""

import math

import pytest

from clarivo.domain.errors import InvalidFormatError, InvalidLengthError
from clarivo.domain.units import (
    METRES_PER_FOOT,
    FeetInches,
    Length,
    LengthFormat,
    UnitSystem,
    format_length,
)

METRIC_2 = LengthFormat(UnitSystem.METRIC, metric_decimals=2)
IMPERIAL_EIGHTHS = LengthFormat(UnitSystem.IMPERIAL, inch_denominator=8)


class TestConversion:
    def test_one_foot_is_exactly_0_3048_m(self) -> None:
        assert Length.from_ft(1.0).to_m() == 0.3048
        assert METRES_PER_FOOT == 0.3048

    def test_from_m_and_to_m_are_identity(self) -> None:
        assert Length.from_m(2.5).to_m() == 2.5

    def test_to_ft(self) -> None:
        # 3.048 m is exactly 10 ft by definition; one division may round by at most 1/2 ulp.
        assert Length.from_m(3.048).to_ft() == pytest.approx(10.0, rel=1e-15)

    def test_feet_inches_round_trip(self) -> None:
        length = Length.from_ft_in(8, 2.375)

        feet_inches = length.to_ft_in()

        assert feet_inches.negative is False
        assert feet_inches.feet == 8
        # Two correctly rounded operations each way: error far below 1e-12 inch.
        assert feet_inches.inches == pytest.approx(2.375, abs=1e-12)

    def test_negative_feet_inches(self) -> None:
        length = Length.from_ft_in(1, 6.0, negative=True)

        assert length.to_m() == pytest.approx(-0.4572, abs=1e-15)
        feet_inches = length.to_ft_in()
        assert (feet_inches.negative, feet_inches.feet) == (True, 1)
        assert feet_inches.inches == pytest.approx(6.0, abs=1e-12)

    def test_inches_above_twelve_are_accepted_and_normalised(self) -> None:
        assert Length.from_ft_in(0, 18.0).to_ft_in().feet == 1

    def test_zero(self) -> None:
        assert Length.zero().to_m() == 0.0
        assert Length.zero().to_ft_in() == FeetInches(negative=False, feet=0, inches=0.0)


class TestArithmetic:
    def test_add_sub_neg_abs(self) -> None:
        a = Length.from_m(2.0)
        b = Length.from_m(0.5)

        assert (a + b).to_m() == 2.5
        assert (a - b).to_m() == 1.5
        assert (-a).to_m() == -2.0
        assert abs(Length.from_m(-3.0)).to_m() == 3.0

    def test_ordering(self) -> None:
        assert Length.from_m(1.0) < Length.from_m(2.0)
        assert Length.from_m(2.0) >= Length.from_m(2.0)

    def test_is_close(self) -> None:
        tolerance = Length.from_m(0.001)

        assert Length.from_m(1.0).is_close(Length.from_m(1.0005), tolerance)
        assert not Length.from_m(1.0).is_close(Length.from_m(1.002), tolerance)


class TestValidation:
    @pytest.mark.parametrize("value_m", [math.nan, math.inf, -math.inf])
    def test_rejects_non_finite(self, value_m: float) -> None:
        with pytest.raises(InvalidLengthError):
            Length.from_m(value_m)

    def test_rejects_non_finite_feet(self) -> None:
        with pytest.raises(InvalidLengthError):
            Length.from_ft(math.nan)

    @pytest.mark.parametrize(("feet", "inches"), [(-1, 0.0), (0, -0.5), (0, math.nan)])
    def test_rejects_bad_feet_inches(self, feet: int, inches: float) -> None:
        with pytest.raises(InvalidLengthError):
            Length.from_ft_in(feet, inches)

    def test_feet_inches_value_object_validates(self) -> None:
        with pytest.raises(InvalidLengthError):
            FeetInches(negative=False, feet=1, inches=12.0)
        with pytest.raises(InvalidLengthError):
            FeetInches(negative=False, feet=-1, inches=0.0)

    @pytest.mark.parametrize("decimals", [-1, 7])
    def test_rejects_bad_metric_decimals(self, decimals: int) -> None:
        with pytest.raises(InvalidFormatError):
            LengthFormat(UnitSystem.METRIC, metric_decimals=decimals)

    @pytest.mark.parametrize("denominator", [0, 3, 128])
    def test_rejects_bad_inch_denominator(self, denominator: int) -> None:
        with pytest.raises(InvalidFormatError):
            LengthFormat(UnitSystem.IMPERIAL, inch_denominator=denominator)


class TestFormatting:
    @pytest.mark.parametrize(
        ("length", "expected"),
        [
            (Length.from_m(2.5), "2.50 m"),
            (Length.from_m(-1.25), "-1.25 m"),
            # Rounds to zero: never print "-0.00".
            (Length.from_m(-0.001), "0.00 m"),
        ],
    )
    def test_metric(self, length: Length, expected: str) -> None:
        assert format_length(length, METRIC_2) == expected

    def test_metric_decimals_are_configurable(self) -> None:
        assert (
            format_length(Length.from_m(3.14159), LengthFormat(UnitSystem.METRIC, 3)) == "3.142 m"
        )

    @pytest.mark.parametrize(
        ("length", "expected"),
        [
            # 2.5 m = 8 ft 2.4252 in -> nearest 1/8 is 2-3/8.
            (Length.from_m(2.5), "8' 2-3/8\""),
            # 0.3 m = 11.811 in -> 11.75 is nearer than 11.875.
            (Length.from_m(0.3), "0' 11-3/4\""),
            (Length.from_m(3.6576), "12' 0\""),
            # Just below 12 ft must carry into the feet, never "11' 12\"".
            (Length.from_ft(12.0 - 1e-9), "12' 0\""),
            (Length.from_ft(-1.5), "-1' 6\""),
            # 4/8 is reduced to 1/2.
            (Length.from_ft_in(1, 0.5), "1' 0-1/2\""),
            # Rounds to zero: no minus sign.
            (Length.from_m(-0.0001), "0' 0\""),
        ],
    )
    def test_imperial_eighths(self, length: Length, expected: str) -> None:
        assert format_length(length, IMPERIAL_EIGHTHS) == expected

    def test_imperial_whole_inches(self) -> None:
        fmt = LengthFormat(UnitSystem.IMPERIAL, inch_denominator=1)

        assert format_length(Length.from_m(2.5), fmt) == "8' 2\""

    def test_imperial_sixty_fourths(self) -> None:
        fmt = LengthFormat(UnitSystem.IMPERIAL, inch_denominator=64)

        # 2.4252 in * 64 = 155.21 -> 155/64 = 2-27/64.
        assert format_length(Length.from_m(2.5), fmt) == "8' 2-27/64\""
