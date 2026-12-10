"""Phase and group delay of transfer functions and impulse responses.

Conventions (CLAUDE.md §4): forward transform ``numpy.fft.rfft`` with kernel ``e^(-j2πft)``, so a
positive delay gives a phase that decreases with frequency, and the group delay
``τ(ω) = -dφ/dω`` is positive.

The group delay is computed without differentiating the phase, from
``τ = Re{ FFT(n·h[n]) / FFT(h[n]) } / fs`` (A. V. Oppenheim and R. W. Schafer, *Discrete-Time
Signal Processing*, 3rd ed., 2010: group delay §5.1; differentiation in frequency §2.9, Table 2.2),
which is
exact at every bin and avoids phase-unwrapping errors.
"""

from __future__ import annotations

import math
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.signals import (
    require_finite_1d,
    require_finite_non_empty,
    require_valid_sample_rate,
)

# Bins whose power is below this fraction of the largest bin have no meaningful phase: their
# group delay is reported as NaN rather than as a number dominated by rounding (1e-12 = -120 dB,
# beyond any acoustic measurement's dynamic range).
GROUP_DELAY_MIN_RELATIVE_POWER: Final = 1e-12


def unwrapped_phase_rad(values: NDArray[np.complex128]) -> NDArray[np.float64]:
    """Phase of a transfer function, unwrapped along frequency (axis 0).

    Args:
        values: Transfer function, frequency as the leading axis.

    Returns:
        Phase in radians, same shape, without 2π jumps between adjacent bins.

    Raises:
        InvalidSignalError: If the values are empty or not finite.
    """
    require_finite_non_empty(values, "values")
    return np.asarray(np.unwrap(np.angle(values), axis=0), dtype=np.float64)


def remove_delay_phase_rad(
    phase_rad: NDArray[np.float64], freqs_hz: NDArray[np.float64], *, delay_s: float
) -> NDArray[np.float64]:
    """Phase left after removing a pure delay: ``φ(f) + 2π·f·delay`` (excess phase for display).

    Args:
        phase_rad: Unwrapped phase, frequency as the leading axis.
        freqs_hz: Frequency of each bin.
        delay_s: Delay to remove (e.g. from ``estimate_delay_s``).

    Returns:
        Phase in radians, same shape as ``phase_rad``.

    Raises:
        InvalidSignalError: If an input is empty or not finite, or their lengths differ.
        InvalidParameterError: If ``delay_s`` is not finite.
    """
    require_finite_non_empty(phase_rad, "phase_rad")
    require_finite_non_empty(freqs_hz, "freqs_hz")
    if freqs_hz.ndim != 1 or phase_rad.shape[0] != freqs_hz.size:
        msg = f"phase_rad {phase_rad.shape} and freqs_hz {freqs_hz.shape} do not match"
        raise InvalidSignalError(msg)
    if not math.isfinite(delay_s):
        msg = f"delay_s must be finite, got {delay_s!r}"
        raise InvalidParameterError(msg)
    linear = 2.0 * np.pi * freqs_hz * delay_s
    return np.asarray(
        phase_rad + linear.reshape(-1, *([1] * (phase_rad.ndim - 1))), dtype=np.float64
    )


def group_delay_s(
    ir: NDArray[np.float64], *, fs_hz: float, n_fft: int | None = None
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Group delay of an impulse response at every rfft bin.

    Args:
        ir: Impulse response.
        fs_hz: Sample rate.
        n_fft: FFT length, >= ``len(ir)`` (zero padding); ``None`` for ``len(ir)``.

    Returns:
        ``(freqs_hz, group_delay_s)``; bins without energy (below -120 dB re the largest) are NaN.

    Raises:
        InvalidSignalError: If the response is empty, not 1-D or not finite.
        InvalidParameterError: If the sample rate or FFT length is invalid.
    """
    require_finite_1d(ir, "ir")
    require_valid_sample_rate(fs_hz)
    n = ir.size if n_fft is None else n_fft
    if n < ir.size:
        msg = f"n_fft must be >= len(ir) = {ir.size}, got {n}"
        raise InvalidParameterError(msg)
    spectrum = np.fft.rfft(ir, n)
    ramp_spectrum = np.fft.rfft(np.arange(ir.size) * ir, n)
    power = np.abs(spectrum) ** 2
    valid = power > GROUP_DELAY_MIN_RELATIVE_POWER * float(np.max(power))
    tau = np.full(spectrum.size, np.nan)
    tau[valid] = np.real(ramp_spectrum[valid] / spectrum[valid]) / fs_hz
    return np.fft.rfftfreq(n, d=1.0 / fs_hz), tau
