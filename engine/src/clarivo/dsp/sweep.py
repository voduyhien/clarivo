"""Exponential sine sweep and its inverse filter.

Source: A. Farina, "Simultaneous measurement of impulse response and distortion with a swept-sine
technique", 108th AES Convention, Paris, 2000, preprint 5093 (§3: sweep law and inverse filter).

The sweep is returned at a peak amplitude of 1.0 (0 dBFS). The caller scales it to a level that
``application.SafetyGuard`` has authorised; the half-Hann fade-in makes the onset gentle, so
starting playback is not a gain step (task 1.0, Q3).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.errors import InvalidParameterError

# Fade lengths. The fade is applied to a sweep, so it spans a frequency range, not a number of
# periods: for a 1 s, 20 Hz-20 kHz sweep the 50 ms fade-in runs from f1 to about 1.4·f1 (half an
# octave), all below the band of interest, so the onset has no click. The 10 ms fade-out covers
# the last ~0.1 octave at the top, i.e. hundreds of periods of a 16-20 kHz tone.
# PENDING-DECISION(task-1.1, Q1): proposed values.
DEFAULT_FADE_IN_S: Final = 0.05
DEFAULT_FADE_OUT_S: Final = 0.01

# Width of the band around the geometric mid frequency used to normalise the inverse filter:
# 1/3 octave averages out the Fresnel ripple of the sweep spectrum.
_NORMALISATION_BAND_OCTAVES: Final = 1.0 / 3.0


def _require_positive_finite(value: float, what: str) -> None:
    if not (math.isfinite(value) and value > 0.0):
        msg = f"{what} must be finite and > 0, got {value!r}"
        raise InvalidParameterError(msg)


@dataclass(frozen=True, slots=True)
class ExponentialSweep:
    """Parameters of an exponential (logarithmic) sine sweep.

    Attributes:
        f_start_hz: Start frequency, ``0 < f_start_hz < f_end_hz``.
        f_end_hz: End frequency, below the Nyquist frequency ``fs_hz / 2``.
        duration_s: Sweep length in seconds, fades included.
        fs_hz: Sample rate.
        fade_in_s: Half-Hann fade-in length.
        fade_out_s: Half-Hann fade-out length; both fades together fit in the sweep.
        n_samples: Sweep length in samples, ``round(duration_s * fs_hz)``.
        rate_s: Farina's ``L = duration_s / ln(f_end_hz / f_start_hz)``: time to sweep by a
            factor ``e`` in frequency.
    """

    f_start_hz: float
    f_end_hz: float
    duration_s: float
    fs_hz: float
    fade_in_s: float = DEFAULT_FADE_IN_S
    fade_out_s: float = DEFAULT_FADE_OUT_S
    n_samples: int = field(init=False)
    rate_s: float = field(init=False)

    def __post_init__(self) -> None:
        _require_positive_finite(self.fs_hz, "fs_hz")
        _require_positive_finite(self.duration_s, "duration_s")
        _require_positive_finite(self.f_start_hz, "f_start_hz")
        _require_positive_finite(self.f_end_hz, "f_end_hz")
        nyquist_hz = self.fs_hz / 2.0
        if not (self.f_start_hz < self.f_end_hz < nyquist_hz):
            msg = (
                f"need f_start_hz < f_end_hz < fs_hz / 2 = {nyquist_hz}, "
                f"got {self.f_start_hz} and {self.f_end_hz}"
            )
            raise InvalidParameterError(msg)
        for value, what in ((self.fade_in_s, "fade_in_s"), (self.fade_out_s, "fade_out_s")):
            if not (math.isfinite(value) and value >= 0.0):
                msg = f"{what} must be finite and >= 0, got {value!r}"
                raise InvalidParameterError(msg)
        if self.fade_in_s + self.fade_out_s > self.duration_s:
            msg = (
                f"fades ({self.fade_in_s} s + {self.fade_out_s} s) are longer than the sweep "
                f"({self.duration_s} s)"
            )
            raise InvalidParameterError(msg)
        n_samples = round(self.duration_s * self.fs_hz)
        if n_samples < 2:  # noqa: PLR2004 - a sweep needs at least a start and an end sample
            msg = f"sweep must have at least 2 samples, got {n_samples}"
            raise InvalidParameterError(msg)
        object.__setattr__(self, "n_samples", n_samples)
        object.__setattr__(
            self, "rate_s", self.duration_s / math.log(self.f_end_hz / self.f_start_hz)
        )


def _half_hann_fades(n_samples: int, n_in: int, n_out: int) -> NDArray[np.float64]:
    """Window of ones with a rising half-Hann over ``n_in`` and a falling one over ``n_out``.

    The first and last samples are exactly 0 whenever the respective fade is non-empty.
    """
    window = np.ones(n_samples)
    if n_in > 0:
        window[:n_in] = 0.5 * (1.0 - np.cos(np.pi * np.arange(n_in) / n_in))
    if n_out > 0:
        window[n_samples - n_out :] = 0.5 * (1.0 - np.cos(np.pi * np.arange(n_out)[::-1] / n_out))
    return window


def generate_sweep(spec: ExponentialSweep) -> NDArray[np.float64]:
    """Generate an exponential sine sweep at a peak amplitude of 1.0 (0 dBFS).

    ``x(t) = sin(2·pi·f1·L·(exp(t/L) - 1))`` with half-Hann fades at both ends (Farina 2000 §3).

    Args:
        spec: Sweep parameters.

    Returns:
        ``spec.n_samples`` samples; first and last sample are 0 when the fades are non-zero.
    """
    t_s = np.arange(spec.n_samples) / spec.fs_hz
    phase_rad = 2.0 * np.pi * spec.f_start_hz * spec.rate_s * np.expm1(t_s / spec.rate_s)
    window = _half_hann_fades(
        spec.n_samples, round(spec.fade_in_s * spec.fs_hz), round(spec.fade_out_s * spec.fs_hz)
    )
    sweep: NDArray[np.float64] = np.sin(phase_rad) * window
    return sweep


def inverse_filter(spec: ExponentialSweep) -> NDArray[np.float64]:
    """Inverse filter of the sweep: time-reversed, with a +6 dB/octave amplitude envelope.

    The sweep has a pink spectrum (energy density proportional to ``1/f``). Reversing it in time
    and weighting by ``exp(-t/L)`` (6 dB/octave) makes ``sweep * inverse`` a band-limited pulse
    with a flat magnitude spectrum, peaking at sample ``n_samples - 1`` (Farina 2000 §3).
    It is scaled so that this magnitude is 1 (0 dB) around the geometric mid-band frequency.

    Args:
        spec: Sweep parameters.

    Returns:
        ``spec.n_samples`` samples.

    Raises:
        InvalidParameterError: If the sweep is so short that no FFT bin falls in the
            normalisation band (the result would otherwise be NaN).
    """
    sweep = generate_sweep(spec)
    t_s = np.arange(spec.n_samples) / spec.fs_hz
    inverse = sweep[::-1] * np.exp(-t_s / spec.rate_s)

    n_fft = 2 * spec.n_samples
    product = np.abs(np.fft.rfft(sweep, n_fft) * np.fft.rfft(inverse, n_fft))
    freqs_hz = np.fft.rfftfreq(n_fft, d=1.0 / spec.fs_hz)
    mid_hz = math.sqrt(spec.f_start_hz * spec.f_end_hz)
    half_band = 2.0 ** (_NORMALISATION_BAND_OCTAVES / 2.0)
    in_band = (freqs_hz >= mid_hz / half_band) & (freqs_hz <= mid_hz * half_band)
    if not np.any(in_band):
        msg = (
            f"no FFT bin falls in the normalisation band around {mid_hz:.1f} Hz; "
            "the sweep is too short for its frequency range"
        )
        raise InvalidParameterError(msg)
    scaled: NDArray[np.float64] = inverse / float(np.mean(product[in_band]))
    return scaled
