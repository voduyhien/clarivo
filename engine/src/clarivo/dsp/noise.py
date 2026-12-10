"""Band levels of a background-noise recording (spec 00-overview, workflow step ③).

Welch's method (Welch 1967, "The use of fast Fourier transform for the estimation of power
spectra", IEEE Trans. Audio Electroacoust. 15(2)): Hann windows of 8192 samples with 50 %
overlap, averaged; the power in a band is the one-sided density integrated over the band, edge
bins in proportion. At 48 kHz a bin is 5.9 Hz wide.

The estimate is unbiased. On 5 s of white noise it scatters by 0.37 dB (one standard deviation)
in the 100 Hz third-octave band, 0.15 dB at 1 kHz and 0.05 dB at 10 kHz; a longer recording
scatters less.
"""

from __future__ import annotations

import math
from typing import Final

import numpy as np
import scipy.signal as sps
from numpy.typing import NDArray

from clarivo.dsp.bands import Band
from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.signals import require_finite_1d, require_valid_sample_rate

# Welch segment length: 0.17 s at 48 kHz, short enough to average about 58 segments over 5 s.
WELCH_SEGMENT_SAMPLES: Final = 8192


def noise_band_levels_dbfs(
    samples: NDArray[np.float64], *, fs_hz: float, bands: tuple[Band, ...]
) -> tuple[float, ...]:
    """RMS level of a recording in each band, in dBFS (0 dBFS = RMS of 1.0, full-scale DC).

    Args:
        samples: The recording, 1-D, in FS.
        fs_hz: Sample rate.
        bands: Bands to report, each below the Nyquist frequency.

    Returns:
        One level per band; ``-inf`` for a band without power.

    Raises:
        InvalidSignalError: If the recording is not 1-D, not finite, or shorter than one
            Welch segment.
        InvalidParameterError: If a band reaches the Nyquist frequency.
    """
    require_finite_1d(samples, "samples")
    require_valid_sample_rate(fs_hz)
    if samples.shape[0] < WELCH_SEGMENT_SAMPLES:
        msg = f"a noise recording needs at least {WELCH_SEGMENT_SAMPLES} samples"
        raise InvalidSignalError(msg)
    if any(band.upper_hz >= fs_hz / 2.0 for band in bands):
        msg = f"every band must lie below fs_hz / 2 = {fs_hz / 2.0} Hz"
        raise InvalidParameterError(msg)
    freqs_hz, density = sps.welch(
        samples, fs=fs_hz, window="hann", nperseg=WELCH_SEGMENT_SAMPLES, scaling="density"
    )
    # Each bin stands for the band +-half a bin around it; a band edge inside a bin takes the
    # matching part of it, so narrow low bands are not rounded to whole bins (up to 0.7 dB at
    # 125 Hz otherwise).
    bin_hz = float(freqs_hz[1] - freqs_hz[0])
    edges_hz = np.append(freqs_hz - bin_hz / 2.0, freqs_hz[-1] + bin_hz / 2.0)
    cumulative = np.concatenate([[0.0], np.cumsum(density * bin_hz)])
    levels = []
    for band in bands:
        upper = float(np.interp(band.upper_hz, edges_hz, cumulative))
        power = upper - float(np.interp(band.lower_hz, edges_hz, cumulative))
        levels.append(10.0 * math.log10(power) if power > 0.0 else -math.inf)
    return tuple(levels)
