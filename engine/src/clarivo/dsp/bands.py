"""Fractional-octave bands and band levels of a transfer function.

One-third-octave band frequencies follow the base-10 system of IEC 61260-1:2014 clause 5: exact
mid-band frequencies ``f_m = 1000 · 10^(n/10)`` Hz and band edges ``f_m · 10^(∓1/20)``, so
adjacent bands share an edge (subclause numbers to be checked against the standard). Only the
band frequencies come from IEC 61260-1: the level is a rectangular energy mean over FFT bins, not
the output of an IEC 61260-1 filter. No other smoothing is applied (CLAUDE.md §4: smoothing is
for display only, and the band mean is the display quantity here).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.signals import require_finite_non_empty

# IEC 61260-1:2014 clause 5: reference frequency of the band series.
REFERENCE_FREQUENCY_HZ: Final = 1_000.0
# IEC 61260-1:2014 clause 5: one-third-octave bands, base-10 system: centres 10^(1/10) apart,
# edges 10^(1/20) from the centre.
THIRD_OCTAVE_BANDS_PER_DECADE: Final = 10
# IEC 61260-1:2014 clause 5: octave bands, base-10 system: centres G = 10^(3/10) apart, i.e.
# 10/3 bands per decade, edges G^(1/2) = 10^(3/20) from the centre.
OCTAVE_BANDS_PER_DECADE: Final = 10 / 3
# Relative tolerance when deciding whether a computed centre lies inside a requested range, so
# that a range given by its exact centres (e.g. 1000.0 .. 1000.0) is not lost to rounding.
_RANGE_REL_TOLERANCE: Final = 1e-9


@dataclass(frozen=True, slots=True)
class Band:
    """One frequency band.

    Attributes:
        center_hz: Exact mid-band frequency.
        lower_hz: Lower edge; bins with ``lower_hz <= f`` belong to the band.
        upper_hz: Upper edge; bins with ``f < upper_hz`` belong to the band.
    """

    center_hz: float
    lower_hz: float
    upper_hz: float

    def __post_init__(self) -> None:
        values = (self.lower_hz, self.center_hz, self.upper_hz)
        if not all(math.isfinite(v) for v in values) or not (
            0.0 < self.lower_hz < self.center_hz < self.upper_hz
        ):
            msg = f"band edges must satisfy 0 < lower < center < upper, got {values!r}"
            raise InvalidParameterError(msg)


def octave_bands(f_low_hz: float, f_high_hz: float) -> tuple[Band, ...]:
    """Return the octave bands whose exact centre lies in ``[f_low_hz, f_high_hz]``.

    Source: IEC 61260-1:2014 clause 5 (base-10 mid-band and band-edge frequencies, ``b = 1``).

    Args:
        f_low_hz: Lowest centre to include, > 0.
        f_high_hz: Highest centre to include, >= ``f_low_hz``.

    Returns:
        Bands in increasing order of frequency.

    Raises:
        InvalidParameterError: If the range is invalid or contains no centre.
    """
    return _fractional_octave_bands(f_low_hz, f_high_hz, OCTAVE_BANDS_PER_DECADE)


def third_octave_bands(f_low_hz: float, f_high_hz: float) -> tuple[Band, ...]:
    """Return the one-third-octave bands whose exact centre lies in ``[f_low_hz, f_high_hz]``.

    Source: IEC 61260-1:2014 clause 5 (base-10 mid-band and band-edge frequencies).

    Args:
        f_low_hz: Lowest centre to include, > 0.
        f_high_hz: Highest centre to include, >= ``f_low_hz``.

    Returns:
        Bands in increasing order of frequency.

    Raises:
        InvalidParameterError: If the range is invalid or contains no centre.
    """
    return _fractional_octave_bands(f_low_hz, f_high_hz, THIRD_OCTAVE_BANDS_PER_DECADE)


def _fractional_octave_bands(
    f_low_hz: float, f_high_hz: float, per_decade: float
) -> tuple[Band, ...]:
    """Bands with centres ``1000 · 10^(n / per_decade)`` and edges half a band either side."""
    if not (math.isfinite(f_low_hz) and math.isfinite(f_high_hz) and 0.0 < f_low_hz <= f_high_hz):
        msg = f"need 0 < f_low_hz <= f_high_hz, got ({f_low_hz!r}, {f_high_hz!r})"
        raise InvalidParameterError(msg)
    half_band = 10.0 ** (1.0 / (2 * per_decade))
    low = f_low_hz * (1.0 - _RANGE_REL_TOLERANCE)
    high = f_high_hz * (1.0 + _RANGE_REL_TOLERANCE)
    # Candidate indices one wider than needed on each side; the exact test is the filter below.
    n_first = math.floor(per_decade * math.log10(low / REFERENCE_FREQUENCY_HZ)) - 1
    n_last = math.ceil(per_decade * math.log10(high / REFERENCE_FREQUENCY_HZ)) + 1
    centres = (
        REFERENCE_FREQUENCY_HZ * 10.0 ** (n / per_decade) for n in range(n_first, n_last + 1)
    )
    bands = [
        Band(center_hz=c, lower_hz=c / half_band, upper_hz=c * half_band)
        for c in centres
        if low <= c <= high
    ]
    if not bands:
        msg = f"no band centre lies in [{f_low_hz}, {f_high_hz}] Hz"
        raise InvalidParameterError(msg)
    return tuple(bands)


def band_levels_db(
    values: NDArray[np.complex128],
    freqs_hz: NDArray[np.float64],
    bands: tuple[Band, ...],
) -> NDArray[np.float64]:
    """Level of a transfer function in each band: ``10·log10(mean |H|²)`` over the band's bins.

    Args:
        values: Transfer function, shape ``(n_freqs,)`` or ``(n_freqs, n_channels)``.
        freqs_hz: Frequency of each bin, shape ``(n_freqs,)``.
        bands: Bands to evaluate.

    Returns:
        Levels in dB re 1 (``-inf`` for a band with zero energy), shape ``(n_bands,)`` or
        ``(n_bands, n_channels)``.

    Raises:
        InvalidSignalError: If the shapes disagree or the values are not finite.
        InvalidParameterError: If a band contains no frequency bin (the frequency resolution is
            too coarse for that band: use a longer IR window).
    """
    power = np.abs(values) ** 2
    levels = []
    for inside in _band_masks(values, freqs_hz, bands):
        with np.errstate(divide="ignore"):
            levels.append(10.0 * np.log10(np.mean(power[inside], axis=0)))
    return np.asarray(levels, dtype=np.float64)


def band_minimum(
    values: NDArray[np.float64],
    freqs_hz: NDArray[np.float64],
    bands: tuple[Band, ...],
) -> NDArray[np.float64]:
    """Smallest value of a real per-bin quantity in each band (e.g. a stability margin in dB).

    A feedback loop rings at its single worst frequency, so a margin is summarised per band by
    its minimum, not by a mean; no smoothing is applied (CLAUDE.md §4).

    Args:
        values: Real quantity per bin, shape ``(n_freqs,)`` or ``(n_freqs, n_channels)``.
        freqs_hz: Frequency of each bin, shape ``(n_freqs,)``.
        bands: Bands to evaluate.

    Returns:
        Minimum per band, shape ``(n_bands,)`` or ``(n_bands, n_channels)``.

    Raises:
        InvalidSignalError: If the values are complex, the shapes disagree, or a value is not
            finite (an open loop's margin of ``+inf`` included: drop those bins first).
        InvalidParameterError: If a band contains no frequency bin.
    """
    if np.iscomplexobj(values):
        msg = "band_minimum needs real values (e.g. a margin in dB), got complex"
        raise InvalidSignalError(msg)
    minima = [np.min(values[inside], axis=0) for inside in _band_masks(values, freqs_hz, bands)]
    return np.asarray(minima, dtype=np.float64)


def _band_masks(
    values: NDArray[np.float64] | NDArray[np.complex128],
    freqs_hz: NDArray[np.float64],
    bands: tuple[Band, ...],
) -> list[NDArray[np.bool_]]:
    """Check the inputs and return, per band, the mask of the bins inside it."""
    require_finite_non_empty(values, "values")
    require_finite_non_empty(freqs_hz, "freqs_hz")
    if freqs_hz.ndim != 1 or values.ndim not in (1, 2) or values.shape[0] != freqs_hz.size:
        msg = f"values {values.shape} do not match freqs_hz {freqs_hz.shape}"
        raise InvalidSignalError(msg)
    masks = []
    for band in bands:
        inside = (freqs_hz >= band.lower_hz) & (freqs_hz < band.upper_hz)
        if not np.any(inside):
            msg = f"no frequency bin in the {band.center_hz:.1f} Hz band"
            raise InvalidParameterError(msg)
        masks.append(inside)
    return masks
