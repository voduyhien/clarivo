"""Lengths stored in metres, converted to feet/inches only for display and input (ADR-0004).

Display conventions (ADR-0004, supplement 2026-12-03): metric as ``"2.50 m"`` with configurable
decimals; imperial as feet and fractional inches, e.g. ``8' 2-3/8"``, rounded to the nearest
``1/inch_denominator`` inch (ties away from zero) with carry into the feet.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Final

from clarivo.domain.errors import InvalidFormatError, InvalidLengthError

# International foot, exact by definition (International Yard and Pound Agreement, 1959).
METRES_PER_FOOT: Final = 0.3048
INCHES_PER_FOOT: Final = 12

# Micrometre resolution is far beyond any field measurement; more decimals would only show noise.
MAX_METRIC_DECIMALS: Final = 6
DEFAULT_METRIC_DECIMALS: Final = 2
# Fractions used on US drawings and tape measures, 1" down to 1/64".
ALLOWED_INCH_DENOMINATORS: Final = frozenset({1, 2, 4, 8, 16, 32, 64})
DEFAULT_INCH_DENOMINATOR: Final = 8


def _require_finite_length(value: float, what: str) -> None:
    if not math.isfinite(value):
        msg = f"{what} must be finite, got {value!r}"
        raise InvalidLengthError(msg)


class UnitSystem(Enum):
    """Unit system used for display and input; storage is always metres."""

    METRIC = "metric"
    IMPERIAL = "imperial"


@dataclass(frozen=True, slots=True)
class FeetInches:
    """A length split into whole feet and inches, with a separate sign.

    Attributes:
        negative: True if the length is below zero.
        feet: Whole feet, ``>= 0``.
        inches: Remaining inches, ``0 <= inches < 12``.
    """

    negative: bool
    feet: int
    inches: float

    def __post_init__(self) -> None:
        if self.feet < 0:
            msg = f"feet must be >= 0, got {self.feet}"
            raise InvalidLengthError(msg)
        if not (0.0 <= self.inches < INCHES_PER_FOOT):
            msg = f"inches must be in [0, {INCHES_PER_FOOT}), got {self.inches!r}"
            raise InvalidLengthError(msg)


@dataclass(frozen=True, slots=True, order=True)
class Length:
    """A signed length stored in metres (ADR-0004).

    Signed because differences of coordinates can be negative. Create it with the ``from_*``
    constructors; the stored value is never in feet, so repeated conversions cannot accumulate
    error.

    Attributes:
        value_m: The length in metres.
    """

    value_m: float

    def __post_init__(self) -> None:
        _require_finite_length(self.value_m, "length")

    @classmethod
    def from_m(cls, value_m: float) -> Length:
        """Create a length from metres."""
        return cls(value_m)

    @classmethod
    def from_ft(cls, value_ft: float) -> Length:
        """Create a length from decimal feet."""
        _require_finite_length(value_ft, "feet")
        return cls(value_ft * METRES_PER_FOOT)

    @classmethod
    def from_ft_in(cls, feet: int, inches: float, *, negative: bool = False) -> Length:
        """Create a length from whole feet and inches.

        Args:
            feet: Whole feet, ``>= 0``.
            inches: Inches, ``>= 0``; values of 12 or more are accepted and carried.
            negative: True for a length below zero.

        Raises:
            InvalidLengthError: If feet or inches are negative or inches are not finite.
        """
        if feet < 0:
            msg = f"feet must be >= 0, got {feet}"
            raise InvalidLengthError(msg)
        _require_finite_length(inches, "inches")
        if inches < 0.0:
            msg = f"inches must be >= 0, got {inches!r}"
            raise InvalidLengthError(msg)
        magnitude_m = (feet + inches / INCHES_PER_FOOT) * METRES_PER_FOOT
        return cls(-magnitude_m if negative else magnitude_m)

    @classmethod
    def zero(cls) -> Length:
        """Return a zero length."""
        return cls(0.0)

    def to_m(self) -> float:
        """Return the length in metres."""
        return self.value_m

    def to_ft(self) -> float:
        """Return the length in decimal feet."""
        return self.value_m / METRES_PER_FOOT

    def to_ft_in(self) -> FeetInches:
        """Return the length split into whole feet and inches (``0 <= inches < 12``)."""
        total_ft = abs(self.value_m) / METRES_PER_FOOT
        feet = math.floor(total_ft)
        # total_ft - feet is exact (Sterbenz) and at most 1 - 2**-53, so the product rounds to at
        # most 12 - ulp(12) and never reaches 12; FeetInches still validates the range.
        inches = (total_ft - feet) * INCHES_PER_FOOT
        return FeetInches(negative=self.value_m < 0.0, feet=feet, inches=inches)

    def is_close(self, other: Length, tolerance: Length) -> bool:
        """Return True if ``|self - other| <= tolerance``."""
        return abs(self.value_m - other.value_m) <= tolerance.value_m

    def __add__(self, other: Length) -> Length:
        return Length(self.value_m + other.value_m)

    def __sub__(self, other: Length) -> Length:
        return Length(self.value_m - other.value_m)

    def __neg__(self) -> Length:
        return Length(-self.value_m)

    def __abs__(self) -> Length:
        return Length(abs(self.value_m))


@dataclass(frozen=True, slots=True)
class LengthFormat:
    """How a length is displayed.

    Attributes:
        unit_system: Metric or imperial display.
        metric_decimals: Decimals shown in metres, ``0..MAX_METRIC_DECIMALS``.
        inch_denominator: Imperial resolution as ``1/inch_denominator`` inch.
    """

    unit_system: UnitSystem
    metric_decimals: int = DEFAULT_METRIC_DECIMALS
    inch_denominator: int = DEFAULT_INCH_DENOMINATOR

    def __post_init__(self) -> None:
        if not (0 <= self.metric_decimals <= MAX_METRIC_DECIMALS):
            msg = f"metric_decimals must be in 0..{MAX_METRIC_DECIMALS}, got {self.metric_decimals}"
            raise InvalidFormatError(msg)
        if self.inch_denominator not in ALLOWED_INCH_DENOMINATORS:
            allowed = sorted(ALLOWED_INCH_DENOMINATORS)
            msg = f"inch_denominator must be one of {allowed}, got {self.inch_denominator}"
            raise InvalidFormatError(msg)


def _round_half_away_from_zero(value: float) -> int:
    """Round a non-negative float to the nearest integer, ties upwards.

    Uses the exact fractional part instead of ``floor(value + 0.5)``, which misrounds values
    just below one half.
    """
    whole = math.floor(value)
    return whole + 1 if value - whole >= 0.5 else whole  # noqa: PLR2004 — one half, by definition


def _format_metric(length: Length, decimals: int) -> str:
    text = f"{length.value_m:.{decimals}f}"
    if float(text) == 0.0:
        text = text.removeprefix("-")
    return f"{text} m"


def _format_imperial(length: Length, denominator: int) -> str:
    total_inches = abs(length.value_m) / METRES_PER_FOOT * INCHES_PER_FOOT
    steps = _round_half_away_from_zero(total_inches * denominator)
    feet, remainder = divmod(steps, INCHES_PER_FOOT * denominator)
    whole_inches, numerator = divmod(remainder, denominator)
    sign = "-" if length.value_m < 0.0 and steps > 0 else ""
    if numerator == 0:
        return f"{sign}{feet}' {whole_inches}\""
    divisor = math.gcd(numerator, denominator)
    fraction = f"{numerator // divisor}/{denominator // divisor}"
    return f"{sign}{feet}' {whole_inches}-{fraction}\""


def format_length(length: Length, fmt: LengthFormat) -> str:
    """Format a length for display.

    Args:
        length: The length to show.
        fmt: Unit system and precision.

    Returns:
        Metric text such as ``2.50 m`` or imperial text such as ``8' 2-3/8"``.
        A value that rounds to zero never carries a minus sign.
    """
    if fmt.unit_system is UnitSystem.METRIC:
        return _format_metric(length, fmt.metric_decimals)
    return _format_imperial(length, fmt.inch_denominator)
