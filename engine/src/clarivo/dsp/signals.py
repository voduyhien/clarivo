"""Input checks shared by the ``dsp`` functions."""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.errors import InvalidSignalError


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


def require_finite_non_empty(signal: NDArray[np.float64], what: str) -> None:
    """Check that an array is non-empty and contains only finite values.

    Raises:
        InvalidSignalError: If the check fails.
    """
    if signal.size == 0:
        msg = f"{what} is empty"
        raise InvalidSignalError(msg)
    if not np.all(np.isfinite(signal)):
        msg = f"{what} contains NaN or infinite values"
        raise InvalidSignalError(msg)
