"""Fractional-octave smoothing of a magnitude response, **for display only**.

Each bin is replaced by the mean power of the bins within ``f·2^(-1/(2N)) .. f·2^(1/(2N))``: a
rectangular 1/N-octave window on the power spectrum, the magnitude part of the smoothing in
P. D. Hatziantoniou and J. N. Mourjopoulos, "Generalized fractional-octave smoothing of audio
and acoustic responses", J. Audio Eng. Soc. 48(4), 2000, pp. 259-280.

Never feed smoothed data to the stability margin or regeneration: those use the unsmoothed
transfer functions (CLAUDE.md §4).
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.signals import require_finite_non_empty


def smooth_fractional_octave_db(
    values: NDArray[np.complex128], freqs_hz: NDArray[np.float64], *, fraction: int
) -> NDArray[np.float64]:
    """Smooth ``|H|²`` over a 1/``fraction``-octave window around every bin, in dB.

    Args:
        values: Transfer function, shape ``(n_freqs,)`` or ``(n_freqs, n_channels)``.
        freqs_hz: Frequency of each bin, >= 0 and strictly increasing, shape ``(n_freqs,)``.
        fraction: N of the 1/N-octave window (3, 6, 12, 24, 48), > 0.

    Returns:
        Smoothed level in dB re 1, same shape as ``values`` (``-inf`` where the window has no
        energy).

    Raises:
        InvalidParameterError: If ``fraction`` is not positive.
        InvalidSignalError: If the inputs are invalid or their shapes differ.
    """
    if fraction <= 0:
        msg = f"fraction must be > 0, got {fraction}"
        raise InvalidParameterError(msg)
    require_finite_non_empty(values, "values")
    require_finite_non_empty(freqs_hz, "freqs_hz")
    if freqs_hz.ndim != 1 or values.ndim not in (1, 2) or values.shape[0] != freqs_hz.size:
        msg = f"values {values.shape} do not match freqs_hz {freqs_hz.shape}"
        raise InvalidSignalError(msg)
    if freqs_hz[0] < 0.0 or np.any(np.diff(freqs_hz) <= 0.0):
        msg = "freqs_hz must be non-negative and strictly increasing"
        raise InvalidSignalError(msg)
    half_window = 2.0 ** (1.0 / (2.0 * fraction))
    lower = np.searchsorted(freqs_hz, freqs_hz / half_window, side="left")
    upper = np.searchsorted(freqs_hz, freqs_hz * half_window, side="right")
    power = np.abs(values) ** 2
    cumulative = np.concatenate([np.zeros((1, *power.shape[1:])), np.cumsum(power, axis=0)])
    counts = (upper - lower).reshape(-1, *([1] * (power.ndim - 1)))
    mean_power = (cumulative[upper] - cumulative[lower]) / counts
    with np.errstate(divide="ignore"):
        return np.asarray(10.0 * np.log10(mean_power), dtype=np.float64)
