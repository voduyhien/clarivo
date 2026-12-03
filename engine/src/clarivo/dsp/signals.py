"""Input checks shared by the ``dsp`` functions."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError


def require_finite_1d(signal: NDArray[np.float64], what: str) -> None:
    """Check that a signal is a non-empty, finite, one-dimensional array.

    Args:
        signal: Signal to check.
        what: Name used in the error message.

    Raises:
        InvalidSignalError: If the check fails.
    """
    if signal.ndim != 1:
        msg = f"{what} must be 1-D, got shape {signal.shape}"
        raise InvalidSignalError(msg)
    require_finite_non_empty(signal, what)


def require_finite_non_empty(
    signal: NDArray[np.float64] | NDArray[np.complex128], what: str
) -> None:
    """Check that an array is non-empty and contains only finite values.

    Args:
        signal: Array to check, any shape.
        what: Name used in the error message.

    Raises:
        InvalidSignalError: If the check fails.
    """
    if signal.size == 0:
        msg = f"{what} is empty"
        raise InvalidSignalError(msg)
    if not np.all(np.isfinite(signal)):
        msg = f"{what} contains NaN or infinite values"
        raise InvalidSignalError(msg)


def require_valid_sample_rate(fs_hz: float) -> None:
    """Check that a sample rate is finite and positive.

    Args:
        fs_hz: Sample rate.

    Raises:
        InvalidParameterError: If the check fails.
    """
    if not (math.isfinite(fs_hz) and fs_hz > 0.0):
        msg = f"fs_hz must be finite and > 0, got {fs_hz!r}"
        raise InvalidParameterError(msg)


def read_only(array: NDArray[Any]) -> NDArray[Any]:
    """Mark an array read-only and return it; frozen dataclasses do not protect array contents."""
    array.setflags(write=False)
    return array
