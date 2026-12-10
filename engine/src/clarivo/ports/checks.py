"""Shared field checks for the value objects of the ports."""

from __future__ import annotations

import math

from clarivo.ports.errors import InvalidPortValueError

# Tesira and MXA920 channel, band and block numbers are 1-based.
FIRST_DEVICE_NUMBER = 1


def require_device_number(value: int, what: str) -> None:
    """Refuse a 1-based device number below 1."""
    if value < FIRST_DEVICE_NUMBER:
        msg = f"{what} must be >= {FIRST_DEVICE_NUMBER}, got {value}"
        raise InvalidPortValueError(msg)


def require_finite(value: float, what: str) -> None:
    """Refuse a non-finite number."""
    if not math.isfinite(value):
        msg = f"{what} must be finite, got {value!r}"
        raise InvalidPortValueError(msg)


def require_positive(value: float, what: str) -> None:
    """Refuse a number that is not finite and > 0."""
    if not (math.isfinite(value) and value > 0.0):
        msg = f"{what} must be finite and > 0, got {value!r}"
        raise InvalidPortValueError(msg)


def require_non_negative(value: float, what: str) -> None:
    """Refuse a number that is not finite and >= 0."""
    if not (math.isfinite(value) and value >= 0.0):
        msg = f"{what} must be finite and >= 0, got {value!r}"
        raise InvalidPortValueError(msg)
