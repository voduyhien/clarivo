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

from clarivo.dsp.errors import InvalidSignalError
from clarivo.dsp.signals import read_only, require_finite_1d, require_valid_sample_rate
from clarivo.dsp.sweep import ExponentialSweep, inverse_filter


@dataclass(frozen=True, slots=True, eq=False)
class SweepImpulseResponse:
    """Result of deconvolving a sweep recording.

    Attributes:
        linear_ir: Linear impulse response, sample 0 = time 0 (start of the sweep playback).
            Same length as the recording.
        harmonic_ir: The ``n_samples - 1`` samples before time 0. The k-th harmonic's IR sits
            ``L·ln(k)`` seconds before the linear IR, i.e. at time ``d - L·ln(k)`` for a
            propagation delay ``d`` (Farina 2000 §4).
        fs_hz: Sample rate.
    """

    linear_ir: NDArray[np.float64]
    harmonic_ir: NDArray[np.float64]
    fs_hz: float

    def __post_init__(self) -> None:
        require_valid_sample_rate(self.fs_hz)
        require_finite_1d(self.linear_ir, "linear_ir")
        require_finite_1d(self.harmonic_ir, "harmonic_ir")
        read_only(self.linear_ir)
        read_only(self.harmonic_ir)


def deconvolve_sweep(recorded: NDArray[np.float64], spec: ExponentialSweep) -> SweepImpulseResponse:
    """Convolve a recording with the sweep's inverse filter and split linear and harmonic parts.

    The linear convolution is computed with FFTs of length ``len(recorded) + n_samples - 1``, so
    nothing wraps around. The linear IR starts at index ``n_samples - 1`` of the result.

    Scale: the IR is relative to the **unscaled** 0 dBFS sweep. If the sweep was played at a
    gain g (as authorised by the SafetyGuard), divide the result by g to get an FS/FS ratio.
    The two-channel path (``dsp.transfer``) needs no such correction: g cancels in the ratio.

    Args:
        recorded: Recording of the system's response to ``generate_sweep(spec)``, starting at
            the first sample of playback and including the decay tail; at least as long as the
            sweep.
        spec: The sweep that was played.

    Returns:
        Linear and harmonic impulse responses.

    Raises:
        InvalidSignalError: If the recording is empty, not 1-D, not finite or shorter than the
            sweep.
    """
    require_finite_1d(recorded, "recorded")
    if len(recorded) < spec.n_samples:
        msg = (
            f"recording ({len(recorded)} samples) is shorter than the sweep "
            f"({spec.n_samples} samples)"
        )
        raise InvalidSignalError(msg)
    inverse = inverse_filter(spec)
    n_full = len(recorded) + len(inverse) - 1
    n_fft = scipy.fft.next_fast_len(n_full, real=True)
    spectrum = np.fft.rfft(recorded, n_fft) * np.fft.rfft(inverse, n_fft)
    full = np.fft.irfft(spectrum, n_fft)[:n_full]
    split = spec.n_samples - 1
    return SweepImpulseResponse(
        linear_ir=full[split:].copy(), harmonic_ir=full[:split].copy(), fs_hz=spec.fs_hz
    )
