"""Cut the linear impulse response out of the circular IR of a sweep measurement.

Deconvolving an exponential sweep over one period gives a circular IR: the linear response
starts at time 0, and the k-th harmonic distortion product appears ``L·ln k`` *before* time 0,
that is at the end of the circular IR (Farina 2000, "Simultaneous measurement of impulse
response and distortion with a swept-sine technique", AES 108th Convention, §3; ``L`` is the
sweep rate ``T / ln(f2/f1)``).

The cut keeps a window just before time 0 as well: the two-channel regularisation is a
zero-phase band-pass around the sweep band, so the IR rings before its main peak, at the lowest
frequencies for a long time. On the simulated bench of task 1.3, dropping that pre-ringing
biased the band levels below 500 Hz by up to 0.34 dB. The window is half the distance to the
2nd harmonic (``L·ln 2`` before time 0), so the harmonics stay outside it.

The harmonics of a path arrive with the path's delay ``d`` too, so the 2nd harmonic's onset lies
``L·ln 2 - d`` before time 0 and the margin left to the window is ``0.5·L·ln 2 - d``. Its own
reverberant tail reaches into the window, decayed by ``60·(0.5·L·ln 2 - d) / RT60`` dB, on top
of the harmonic's own level below the fundamental: about 18 dB for the 3 s full-band sweep of
task 2.6 (L5) at RT60 = 0.5 s and d = 0, 9 dB at RT60 = 1 s. Use longer sweeps in reverberant
rooms.

Re-implemented from the Phase 1 spike (``spike/bench/analysis.py``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.signals import read_only, require_finite_non_empty, require_valid_sample_rate
from clarivo.dsp.sweep import ExponentialSweep

# Harmonics up to this order are cut from the end of the circular IR. Above the 20th order a
# loudspeaker's distortion at measurement level is assumed to be below the noise floor (an
# assumption of task 1.3, not measured: check the harmonic IR on the bench).
HARMONIC_GUARD_ORDER: Final = 20
# Share of the gap between time 0 and the 2nd harmonic (L·ln 2) kept before time 0 as linear
# pre-ringing: the middle of the gap, as far as possible from both.
PRE_RINGING_SHARE: Final = 0.5
# Circular IRs are (samples,) or (samples, channels).
_MAX_NDIM: Final = 2


@dataclass(frozen=True, slots=True)
class LinearIr:
    """Linear part of a measured IR: a short window before time 0, then the causal response.

    Attributes:
        samples: IR, shape (n_samples, n_channels), read-only. Time 0 (the loopback reference
            of the two-channel measurement) is at ``time_zero_sample``.
        time_zero_sample: Index of time 0 in ``samples``.
        fs_hz: Sample rate.
    """

    samples: NDArray[np.float64]
    time_zero_sample: int
    fs_hz: float

    def __post_init__(self) -> None:
        if self.samples.ndim != _MAX_NDIM:
            msg = f"samples must be (n_samples, n_channels), got shape {self.samples.shape}"
            raise InvalidSignalError(msg)
        if not np.all(np.isfinite(self.samples)):
            msg = "samples must be finite"
            raise InvalidSignalError(msg)
        require_valid_sample_rate(self.fs_hz)
        if isinstance(self.time_zero_sample, bool) or not (
            0 <= self.time_zero_sample <= self.samples.shape[0]
        ):
            msg = (
                f"time_zero_sample must lie in 0..{self.samples.shape[0]}, "
                f"got {self.time_zero_sample!r}"
            )
            raise InvalidParameterError(msg)
        # A private, read-only copy: records holding it are shared between threads.
        object.__setattr__(
            self, "samples", read_only(np.array(self.samples, dtype=np.float64, copy=True))
        )

    def times_s(self) -> NDArray[np.float64]:
        """Time of every sample relative to time 0, in seconds (negative before time 0)."""
        n = self.samples.shape[0]
        times: NDArray[np.float64] = (np.arange(n) - self.time_zero_sample) / self.fs_hz
        return times


def linear_ir_length(n_samples: int, sweep: ExponentialSweep) -> int:
    """Samples of a circular IR kept as causal linear response, before the harmonic region.

    Args:
        n_samples: Length of the circular IR.
        sweep: The sweep that was played.

    Returns:
        ``n_samples`` minus the span of harmonics 2..``HARMONIC_GUARD_ORDER``.

    Raises:
        InvalidSignalError: If the IR is too short to hold any linear response.
    """
    guard = math.ceil(sweep.rate_s * math.log(HARMONIC_GUARD_ORDER) * sweep.fs_hz)
    n_linear = n_samples - guard
    if n_linear <= 0:
        msg = (
            f"an IR of {n_samples} samples is too short to separate the linear response from "
            f"the harmonics ({guard} samples)"
        )
        raise InvalidSignalError(msg)
    return n_linear


def pre_ringing_length(sweep: ExponentialSweep) -> int:
    """Samples before time 0 (the end of the circular IR) kept as linear pre-ringing."""
    return math.floor(PRE_RINGING_SHARE * sweep.rate_s * math.log(2.0) * sweep.fs_hz)


def extract_linear_ir(
    circular_ir: NDArray[np.float64],
    sweep: ExponentialSweep,
    *,
    max_length_s: float | None = None,
) -> LinearIr:
    """Cut the linear IR out of a circular sweep IR, every channel the same way.

    No smoothing and no taper: the samples are copied as they are (CLAUDE.md §4).

    Args:
        circular_ir: Circular IR, shape (n,) or (n, channels), e.g. from
            ``dsp.transfer.impulse_response``; sample rate ``sweep.fs_hz``.
        sweep: The sweep that was played.
        max_length_s: Longest causal part to keep. Choose at least 2 x RT60 (CLAUDE.md §4). None
            keeps everything before the harmonic region.

    Returns:
        The pre-ringing window followed by the causal part, as (n, channels).

    Raises:
        InvalidSignalError: If the IR is not finite, has the wrong shape or is too short.
        InvalidParameterError: If ``max_length_s`` is not positive and finite.
    """
    if circular_ir.ndim == 0 or circular_ir.ndim > _MAX_NDIM:
        msg = f"circular_ir must be (n,) or (n, channels), got shape {circular_ir.shape}"
        raise InvalidSignalError(msg)
    require_finite_non_empty(circular_ir, "circular_ir")
    ir = circular_ir.reshape(circular_ir.shape[0], -1)
    n = ir.shape[0]
    n_linear = linear_ir_length(n, sweep)
    if max_length_s is not None:
        if not (math.isfinite(max_length_s) and max_length_s > 0.0):
            msg = f"max_length_s must be finite and > 0, got {max_length_s!r}"
            raise InvalidParameterError(msg)
        n_requested = round(max_length_s * sweep.fs_hz)
        if n_requested < 1:
            msg = f"max_length_s {max_length_s!r} keeps no sample at {sweep.fs_hz} Hz"
            raise InvalidParameterError(msg)
        n_linear = min(n_linear, n_requested)
    n_pre = pre_ringing_length(sweep)
    samples = np.concatenate([ir[n - n_pre :], ir[:n_linear]], axis=0).astype(np.float64)
    return LinearIr(samples=samples, time_zero_sample=n_pre, fs_hz=sweep.fs_hz)
