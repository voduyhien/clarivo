"""A and C frequency weightings and weighted band sums.

Source: IEC 61672-1:2013 Annex E, analytical expressions (equation numbers TO VERIFY):

    C(f) = 20·lg( f4²·f² / ((f² + f1²)·(f² + f4²)) ) - C1000
    A(f) = 20·lg( f4²·f⁴ / ((f² + f1²)·sqrt(f² + f2²)·sqrt(f² + f3²)·(f² + f4²)) ) - A1000

with the pole frequencies and the normalisation constants below. Used for dB(A) and dB(C) noise
levels from band levels (e.g. the background noise for STI, task 2.2).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.errors import InvalidSignalError
from clarivo.dsp.signals import require_finite_non_empty

# IEC 61672-1:2013 Annex E (equation numbers TO VERIFY): pole frequencies of the weighting networks.
F1_HZ: Final = 20.598997
F2_HZ: Final = 107.65265
F3_HZ: Final = 737.86223
F4_HZ: Final = 12_194.217
# IEC 61672-1:2013 Annex E: normalisation constants, the uncorrected weightings at 1 kHz.
A1000_DB: Final = -2.000
C1000_DB: Final = -0.062


def a_weighting_db(freqs_hz: NDArray[np.float64]) -> NDArray[np.float64]:
    """A-weighting in dB at each frequency (IEC 61672-1:2013 Annex E).

    Args:
        freqs_hz: Frequencies, finite and >= 0.

    Returns:
        Weighting in dB, same shape (``-inf`` at 0 Hz).

    Raises:
        InvalidSignalError: If the frequencies are empty, not finite, or negative.
    """
    f2 = _squared_frequencies(freqs_hz)
    with np.errstate(divide="ignore"):
        ratio = (F4_HZ**2 * f2**2) / (
            (f2 + F1_HZ**2) * np.sqrt(f2 + F2_HZ**2) * np.sqrt(f2 + F3_HZ**2) * (f2 + F4_HZ**2)
        )
        return np.asarray(20.0 * np.log10(ratio) - A1000_DB, dtype=np.float64)


def c_weighting_db(freqs_hz: NDArray[np.float64]) -> NDArray[np.float64]:
    """C-weighting in dB at each frequency (IEC 61672-1:2013 Annex E).

    Args:
        freqs_hz: Frequencies, finite and >= 0.

    Returns:
        Weighting in dB, same shape (``-inf`` at 0 Hz).

    Raises:
        InvalidSignalError: If the frequencies are empty, not finite, or negative.
    """
    f2 = _squared_frequencies(freqs_hz)
    with np.errstate(divide="ignore"):
        ratio = (F4_HZ**2 * f2) / ((f2 + F1_HZ**2) * (f2 + F4_HZ**2))
        return np.asarray(20.0 * np.log10(ratio) - C1000_DB, dtype=np.float64)


def weighted_sum_db(
    band_levels_db: NDArray[np.float64],
    centres_hz: NDArray[np.float64],
    weighting: Callable[[NDArray[np.float64]], NDArray[np.float64]],
) -> float:
    """Total weighted level of band levels: ``10·lg sum 10^((L_i + W(f_i)) / 10)``.

    Args:
        band_levels_db: Band levels (e.g. dB SPL per one-third octave).
        centres_hz: Band centre frequencies, same shape.
        weighting: ``a_weighting_db`` or ``c_weighting_db``.

    Returns:
        The weighted total in the same reference as the band levels.

    Raises:
        InvalidSignalError: If the inputs are invalid or their shapes differ.
    """
    require_finite_non_empty(band_levels_db, "band_levels_db")
    if band_levels_db.shape != centres_hz.shape:
        msg = f"band_levels_db {band_levels_db.shape} and centres_hz {centres_hz.shape} differ"
        raise InvalidSignalError(msg)
    weighted = band_levels_db + weighting(centres_hz)
    return float(10.0 * np.log10(np.sum(10.0 ** (weighted / 10.0))))


def _squared_frequencies(freqs_hz: NDArray[np.float64]) -> NDArray[np.float64]:
    require_finite_non_empty(freqs_hz, "freqs_hz")
    if np.any(freqs_hz < 0.0):
        msg = "frequencies must be >= 0"
        raise InvalidSignalError(msg)
    return np.asarray(freqs_hz, dtype=np.float64) ** 2
