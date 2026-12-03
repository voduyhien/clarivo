"""Single-channel impulse response from a sweep recording, with harmonic separation.

Source: A. Farina, "Simultaneous measurement of impulse response and distortion with a swept-sine
technique", 108th AES Convention, Paris, 2000, preprint 5093 (§3-§4).

Use this when no loopback reference is recorded, or to inspect harmonic distortion. The main
measurement path in Clarivo is the two-channel transfer function (``dsp.transfer``), which also
removes the response of the playback chain.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import scipy.fft
from numpy.typing import NDArray

from clarivo.dsp.signals import require_finite_1d
from clarivo.dsp.sweep import ExponentialSweep, inverse_filter


@dataclass(frozen=True, slots=True, eq=False)
class SweepImpulseResponse:
    """Result of deconvolving a sweep recording.

    Attributes:
        linear_ir: Linear impulse response, sample 0 = time 0 (start of the sweep playback).
            Same length as the recording.
        harmonic_ir: The ``n_samples - 1`` samples before time 0. The k-th harmonic's IR sits
            ``L·ln(k)`` seconds before its end (Farina 2000 §4).
        fs_hz: Sample rate.
    """

    linear_ir: NDArray[np.float64]
    harmonic_ir: NDArray[np.float64]
    fs_hz: float


def deconvolve_sweep(recorded: NDArray[np.float64], spec: ExponentialSweep) -> SweepImpulseResponse:
    """Convolve a recording with the sweep's inverse filter and split linear and harmonic parts.

    The linear convolution is computed with FFTs of length ``len(recorded) + n_samples - 1``, so
    nothing wraps around. The linear IR starts at index ``n_samples - 1`` of the result.

    Args:
        recorded: Recording of the system's response to ``generate_sweep(spec)``, starting at
            the first sample of playback and including the decay tail.
        spec: The sweep that was played.

    Returns:
        Linear and harmonic impulse responses.

    Raises:
        InvalidSignalError: If the recording is empty, not 1-D or not finite.
    """
    require_finite_1d(recorded, "recorded")
    inverse = inverse_filter(spec)
    n_full = len(recorded) + len(inverse) - 1
    n_fft = scipy.fft.next_fast_len(n_full, real=True)
    spectrum = np.fft.rfft(recorded, n_fft) * np.fft.rfft(inverse, n_fft)
    full = np.fft.irfft(spectrum, n_fft)[:n_full]
    split = spec.n_samples - 1
    return SweepImpulseResponse(
        linear_ir=full[split:].copy(), harmonic_ir=full[:split].copy(), fs_hz=spec.fs_hz
    )
