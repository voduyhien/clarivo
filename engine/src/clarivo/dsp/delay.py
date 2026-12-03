"""Sub-sample delay of an impulse response: time of its band-limited peak.

The IR is treated as band-limited and periodic (as returned by ``dsp.transfer.impulse_response``).
Its continuous-time value between samples is rebuilt by Whittaker-Shannon (sinc) interpolation
over a window around the largest sample, and the peak of the absolute value is located with a
bounded scalar search. For the zero-phase pulse of an electrical path (loopback, G test) the peak
is exactly the delay. For acoustic paths it is the time of the strongest arrival, which is the
direct sound unless a reflection is stronger. Decision 1.1-Q4 (2026-12-03): the peak is the delay
for Phase 1; an onset (first-arrival) method follows in Phase 2 for precedence at seats.

Source: C. E. Shannon, "Communication in the presence of noise", Proc. IRE 37(1), 1949 (sampling
theorem and its interpolation formula).
"""

from __future__ import annotations

from typing import Final

import numpy as np
import scipy.optimize
from numpy.typing import NDArray

from clarivo.dsp.errors import InvalidSignalError
from clarivo.dsp.signals import require_finite_1d, require_valid_sample_rate

# Half-width of the sinc interpolation window. The truncated sinc tails beyond 64 samples are
# below 1/(pi·64) ≈ 0.5 % of a sample's weight and alternate in sign, so the peak position moves
# by far less than the 0.1-sample requirement.
SINC_HALF_WIDTH_SAMPLES: Final = 64

# Search tolerance of the peak position; 100 times finer than the 0.1-sample requirement.
PEAK_SEARCH_TOLERANCE_SAMPLES: Final = 1e-3


def estimate_delay_samples(ir: NDArray[np.float64]) -> float:
    """Return the position of the IR's largest absolute value, in fractional samples.

    The window around the peak wraps around the array. That is right for the periodic IRs of
    ``dsp.transfer.impulse_response``; for a non-periodic IR (e.g. ``SweepImpulseResponse``)
    with its peak within 64 samples of either end, the window reads from the other end.

    Args:
        ir: Impulse response, periodic over its length (sample 0 = time 0).

    Returns:
        Delay in samples. When the peak is at the start of the array the result may be slightly
        negative (down to -1), and near the end it may exceed ``len(ir) - 1`` (by under 1).

    Raises:
        InvalidSignalError: If the IR is empty, not 1-D, not finite or all zeros.
    """
    require_finite_1d(ir, "ir")
    if not np.any(ir):
        msg = "ir is all zeros; it has no peak"
        raise InvalidSignalError(msg)
    n = len(ir)
    peak = int(np.argmax(np.abs(ir)))
    offsets = np.arange(-SINC_HALF_WIDTH_SAMPLES, SINC_HALF_WIDTH_SAMPLES + 1)
    window = ir[(peak + offsets) % n]

    def negative_magnitude(t: float) -> float:
        # Band-limited value at fractional offset t from the peak sample.
        return -abs(float(np.dot(window, np.sinc(t - offsets))))

    result = scipy.optimize.minimize_scalar(
        negative_magnitude,
        bounds=(-1.0, 1.0),
        method="bounded",
        options={"xatol": PEAK_SEARCH_TOLERANCE_SAMPLES},
    )
    return peak + float(result.x)


def estimate_delay_s(ir: NDArray[np.float64], fs_hz: float) -> float:
    """Return ``estimate_delay_samples(ir) / fs_hz``, the delay in seconds.

    Args:
        ir: Impulse response, as for ``estimate_delay_samples``.
        fs_hz: Sample rate.

    Raises:
        InvalidSignalError: As ``estimate_delay_samples``.
        InvalidParameterError: If ``fs_hz`` is not finite and positive.
    """
    require_valid_sample_rate(fs_hz)
    return estimate_delay_samples(ir) / fs_hz
