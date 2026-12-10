"""Octave and one-third-octave band-pass filters for room-acoustic analysis (ISO 3382).

Each band is a digital Butterworth band-pass of order 6 (prototype order 3), designed by the
bilinear transform with the band edges pre-warped, so the digital filter is exactly 3 dB down at
the IEC 61260-1:2014 clause 5 band edges. Filters run as second-order sections.

**Oversampling near Nyquist.** The bilinear transform compresses frequencies near Nyquist, which
steepens one skirt and flattens the other. At 48 kHz the 8 kHz octave filter then misses the
class 1 limit one octave below its centre by about 1 dB (41.3 dB against 42.5 dB). A band whose
upper edge lies above an eighth of the sample rate is therefore designed and run at a power-of-two
multiple of the sample rate (polyphase resampling, ``scipy.signal.resample_poly``). The
resampler's own anti-aliasing filter rolls off towards the original Nyquist frequency, so bands
whose upper edge lies above ``MAX_UPPER_EDGE_OF_FS`` of the sample rate are refused. Measured on
the whole chain at 48 kHz, every allowed band is 3.0 dB down at both edges (unit tests); the
class 1 stop-band limits of IEC 61260-1:2014 Table 1 are checked on the IIR part and marked TO
VERIFY against the standard text.

Decay analysis can filter **time-reversed** (B. Rasmussen, J. H. Rindel and H. Henriksen, J.
Audio Eng. Soc. 1991; reference to verify): the filter's own ringing then lies before the onset
instead of on the decay, which lowers the smallest reliable product of bandwidth and
reverberation time. Energy ratios (C50, C80, D50) use ordinary forward filtering, so energy is
never moved to before the direct sound.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray
from scipy import signal as sps

from clarivo.dsp.bands import Band
from clarivo.dsp.errors import InvalidParameterError
from clarivo.dsp.signals import read_only, require_finite_1d, require_valid_sample_rate

# Butterworth prototype order; the band-pass has twice this order (6), the order commonly used
# to meet IEC 61260-1 class 1 for octave and one-third-octave filters.
BUTTERWORTH_PROTOTYPE_ORDER: Final = 3
# Highest band upper edge, as a fraction of the design sample rate, at which the bilinear
# warping still leaves the class 1 skirts intact. Found by evaluating every octave filter at
# 48 kHz: the 4 kHz octave (upper edge 5.6 kHz = 0.12 fs) passes, the 8 kHz octave (11.2 kHz =
# 0.23 fs) fails by 1.2 dB; at 96 kHz the 8 kHz octave (0.12 fs) passes. So: an eighth.
MAX_UPPER_EDGE_FRACTION: Final = 0.125
# Highest band upper edge, as a fraction of the signal's sample rate, that the whole chain
# (resampler included) passes correctly. Measured at 48 kHz: the 16 kHz third octave (upper edge
# 0.37 fs) is 3.02 dB down at its edge; the 20 kHz third octave and 16 kHz octave (0.47 fs) are
# 6.2 dB down, because the resampler's anti-aliasing filter cuts in near the original Nyquist.
MAX_UPPER_EDGE_OF_FS: Final = 0.4


@dataclass(frozen=True, slots=True)
class BandFilter:
    """A designed band-pass filter.

    Attributes:
        band: Band the filter passes; its edges are the filter's -3 dB points.
        fs_hz: Sample rate of the signals the filter is applied to.
        oversampling: Integer factor; the coefficients are designed for ``fs_hz · oversampling``
            and the signal is resampled up and back around the filtering.
        sos: Second-order sections, shape ``(n_sections, 6)``, read-only.
    """

    band: Band
    fs_hz: float
    oversampling: int
    sos: NDArray[np.float64]

    @property
    def design_fs_hz(self) -> float:
        """Sample rate the coefficients are designed for."""
        return self.fs_hz * self.oversampling


def design_band_filter(band: Band, *, fs_hz: float) -> BandFilter:
    """Design the Butterworth band-pass filter of one band.

    Args:
        band: Band to pass (from ``octave_bands`` or ``third_octave_bands``).
        fs_hz: Sample rate of the signals to filter.

    Returns:
        The filter, with read-only coefficients.

    Raises:
        InvalidParameterError: If the sample rate is invalid or the band's upper edge is not
            below ``MAX_UPPER_EDGE_OF_FS`` of it (the Nyquist frequency included).
    """
    require_valid_sample_rate(fs_hz)
    if band.upper_hz >= fs_hz / 2.0:
        msg = (
            f"the {band.center_hz:.0f} Hz band reaches {band.upper_hz:.0f} Hz, not below the "
            f"Nyquist frequency {fs_hz / 2.0:.0f} Hz"
        )
        raise InvalidParameterError(msg)
    if band.upper_hz > MAX_UPPER_EDGE_OF_FS * fs_hz:
        msg = (
            f"the {band.center_hz:.0f} Hz band reaches {band.upper_hz:.0f} Hz, above "
            f"{MAX_UPPER_EDGE_OF_FS:g} fs = {MAX_UPPER_EDGE_OF_FS * fs_hz:.0f} Hz, where the "
            "resampler attenuates: use a higher sample rate"
        )
        raise InvalidParameterError(msg)
    oversampling = 2 ** max(
        0, math.ceil(math.log2(band.upper_hz / (MAX_UPPER_EDGE_FRACTION * fs_hz)))
    )
    sos = sps.butter(
        BUTTERWORTH_PROTOTYPE_ORDER,
        [band.lower_hz, band.upper_hz],
        btype="bandpass",
        output="sos",
        fs=fs_hz * oversampling,
    )
    return BandFilter(
        band=band,
        fs_hz=fs_hz,
        oversampling=oversampling,
        sos=read_only(np.asarray(sos, dtype=np.float64)),
    )


def band_filter_response_db(filt: BandFilter, freqs_hz: NDArray[np.float64]) -> NDArray[np.float64]:
    """Magnitude response of a band filter's IIR part in dB at the given frequencies.

    The polyphase resampling around an oversampled filter is not included; it is flat to within
    0.05 dB up to the highest allowed band edge (``MAX_UPPER_EDGE_OF_FS``).

    Args:
        filt: Designed filter.
        freqs_hz: Frequencies, each in ``[0, fs_hz/2]``.

    Returns:
        ``20·log10 |H(f)|``, same shape as ``freqs_hz`` (``-inf`` where the response is zero).
    """
    _, response = sps.sosfreqz(np.array(filt.sos), worN=freqs_hz, fs=filt.design_fs_hz)
    with np.errstate(divide="ignore"):
        return np.asarray(20.0 * np.log10(np.abs(response)), dtype=np.float64)


def apply_band_filter(
    signal: NDArray[np.float64], filt: BandFilter, *, time_reversed: bool = False
) -> NDArray[np.float64]:
    """Filter a signal through one band filter.

    Args:
        signal: Finite 1-D signal sampled at ``filt.fs_hz``.
        filt: Designed filter.
        time_reversed: Filter the reversed signal and reverse the result (for decay analysis,
            Rasmussen et al. 1991); ``False`` filters forward in time.

    Returns:
        New array, same length as ``signal``.

    Raises:
        InvalidSignalError: If the signal is empty, not 1-D or not finite.
    """
    require_finite_1d(signal, "signal")
    x = signal[::-1] if time_reversed else signal
    if filt.oversampling > 1:
        x = sps.resample_poly(x, filt.oversampling, 1)
    y = sps.sosfilt(np.array(filt.sos), x)
    if filt.oversampling > 1:
        y = sps.resample_poly(y, 1, filt.oversampling)[: signal.size]
    out = y[::-1] if time_reversed else y
    return np.array(out, dtype=np.float64)
