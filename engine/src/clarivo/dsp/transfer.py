"""Two-channel transfer function (measured over loopback) with frequency-dependent regularisation.

``H(f) = Y(f)·conj(X(f)) / (|X(f)|² + eps(f))``, the Tikhonov-regularised spectral division of
O. Kirkeby and P. A. Nelson, "Digital filter design for inversion problems in sound reproduction",
J. Audio Eng. Soc. 47(7/8), 1999, pp. 583-595, with ``eps`` small inside the stimulus band and
large outside it, so that bins where the stimulus has no energy do not amplify noise.

Dividing by the loopback removes the playback chain (DVS, Dante, converters) and any level or
spectrum error of the stimulus. Measured and reference channels must be **sample-synchronous**
(same Dante/DVS clock) and long enough to hold the sweep plus the decay tail (at least
2 x RT60, CLAUDE.md §4), because the FFT is circular. No smoothing is applied (CLAUDE.md §4).

Conventions (CLAUDE.md §4): forward transform ``numpy.fft.rfft``; frequency is the leading axis;
``values`` has shape ``(n_freqs, n_channels)``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.signals import (
    read_only,
    require_finite_1d,
    require_finite_non_empty,
    require_valid_sample_rate,
)

# Regularisation relative to max|X|². The in-band bias is -20·log10(1 + eps/|X|²): with -60 dB it
# is under 0.01 dB where the stimulus is within 30 dB of its peak (a pink sweep over 20 Hz-20 kHz
# spans 30 dB) and 0.086 dB at 40 dB below the peak. 0 dB out of
# band caps |H| there at about |Y| / (2·max|X|). A 1/3-octave cos² transition avoids a sharp
# edge in eps, which would ring in the impulse response.
# PENDING-DECISION(task-1.1, Q3): proposed values.
DEFAULT_IN_BAND_REGULARISATION_DB: Final = -60.0
DEFAULT_OUT_OF_BAND_REGULARISATION_DB: Final = 0.0
DEFAULT_TRANSITION_OCTAVES: Final = 1.0 / 3.0

_MATRIX_NDIM: Final = 2


@dataclass(frozen=True, slots=True)
class Regularisation:
    """Frequency-dependent regularisation of the spectral division.

    Attributes:
        band_hz: ``(f_low_hz, f_high_hz)`` where the stimulus has energy, usually the sweep band.
        in_band_db: eps inside the band, in dB re ``max|X|²``.
        out_of_band_db: eps outside the band and its transitions, in dB re ``max|X|²``.
        transition_octaves: Width of the cos² transition just outside each band edge.
    """

    band_hz: tuple[float, float]
    in_band_db: float = DEFAULT_IN_BAND_REGULARISATION_DB
    out_of_band_db: float = DEFAULT_OUT_OF_BAND_REGULARISATION_DB
    transition_octaves: float = DEFAULT_TRANSITION_OCTAVES

    def __post_init__(self) -> None:
        f_low, f_high = self.band_hz
        if not (math.isfinite(f_low) and math.isfinite(f_high) and 0.0 < f_low < f_high):
            msg = f"band_hz must satisfy 0 < f_low < f_high (finite), got {self.band_hz}"
            raise InvalidParameterError(msg)
        if not (math.isfinite(self.in_band_db) and math.isfinite(self.out_of_band_db)):
            msg = "regularisation levels must be finite"
            raise InvalidParameterError(msg)
        if self.in_band_db > self.out_of_band_db:
            msg = (
                f"in_band_db ({self.in_band_db}) must not exceed out_of_band_db "
                f"({self.out_of_band_db})"
            )
            raise InvalidParameterError(msg)
        if not (math.isfinite(self.transition_octaves) and self.transition_octaves >= 0.0):
            msg = f"transition_octaves must be finite and >= 0, got {self.transition_octaves}"
            raise InvalidParameterError(msg)


@dataclass(frozen=True, slots=True, eq=False)
class TransferFunction:
    """Complex transfer function of one or more channels against one reference.

    Attributes:
        freqs_hz: Frequency axis, ``rfftfreq(n_fft, 1 / fs_hz)``.
        values: Complex FS/FS ratios, shape ``(n_freqs, n_channels)``.
        fs_hz: Sample rate.
        n_fft: Transform length (the recording length); needed to return to the time domain.
    """

    freqs_hz: NDArray[np.float64]
    values: NDArray[np.complex128]
    fs_hz: float
    n_fft: int

    def __post_init__(self) -> None:
        require_valid_sample_rate(self.fs_hz)
        if self.values.ndim != _MATRIX_NDIM:
            msg = f"values must be (n_freqs, n_channels), got shape {self.values.shape}"
            raise InvalidSignalError(msg)
        n_freqs = self.n_fft // 2 + 1
        if not (self.freqs_hz.shape == (n_freqs,) and self.values.shape[0] == n_freqs):
            msg = (
                f"n_fft {self.n_fft} needs {n_freqs} frequencies, got freqs_hz "
                f"{self.freqs_hz.shape} and values {self.values.shape}"
            )
            raise InvalidSignalError(msg)
        read_only(self.freqs_hz)
        read_only(self.values)


def regularisation_weights(
    freqs_hz: NDArray[np.float64], regularisation: Regularisation
) -> NDArray[np.float64]:
    """Return eps(f) / max|X|² as linear power ratios.

    Inside ``band_hz`` (edges included) the weight is ``in_band_db``; beyond each edge it rises
    to ``out_of_band_db`` along ``sin²`` in log-frequency over ``transition_octaves``, with the
    level interpolated in dB.

    Args:
        freqs_hz: Frequencies, >= 0.
        regularisation: Settings.

    Returns:
        Weights, same shape as ``freqs_hz``.
    """
    f_low, f_high = regularisation.band_hz
    with np.errstate(divide="ignore"):
        # Distance outside the band in octaves; 0 inside, +inf at DC.
        below = np.log2(f_low / np.maximum(freqs_hz, 0.0))
        above = np.log2(np.maximum(freqs_hz, 0.0) / f_high)
    octaves_outside = np.maximum(np.maximum(below, above), 0.0)
    if regularisation.transition_octaves > 0.0:
        x = np.minimum(octaves_outside / regularisation.transition_octaves, 1.0)
    else:
        x = (octaves_outside > 0.0).astype(np.float64)
    blend = np.sin(0.5 * np.pi * x) ** 2
    level_db = (
        regularisation.in_band_db
        + (regularisation.out_of_band_db - regularisation.in_band_db) * blend
    )
    weights: NDArray[np.float64] = 10.0 ** (level_db / 10.0)
    return weights


def transfer_function(
    measured: NDArray[np.float64],
    reference: NDArray[np.float64],
    fs_hz: float,
    regularisation: Regularisation,
) -> TransferFunction:
    """Compute ``H = Y·conj(X) / (|X|² + eps)`` for every measured channel.

    Args:
        measured: Recorded channels, shape ``(n_samples,)`` or ``(n_samples, n_channels)``.
        reference: Loopback of the stimulus, shape ``(n_samples,)``, sample-synchronous.
        fs_hz: Sample rate.
        regularisation: Stimulus band and regularisation levels.

    Returns:
        Transfer function with ``values`` of shape ``(n_samples // 2 + 1, n_channels)``.

    Raises:
        InvalidSignalError: On empty, non-finite, wrongly shaped or mismatched signals, or a
            silent reference.
        InvalidParameterError: If ``fs_hz`` is invalid or the band reaches the Nyquist frequency.
    """
    require_valid_sample_rate(fs_hz)
    if regularisation.band_hz[1] >= fs_hz / 2.0:
        msg = f"band {regularisation.band_hz} reaches the Nyquist frequency {fs_hz / 2.0} Hz"
        raise InvalidParameterError(msg)
    require_finite_1d(reference, "reference")
    if measured.ndim not in (1, _MATRIX_NDIM):
        msg = f"measured must be 1-D or 2-D, got shape {measured.shape}"
        raise InvalidSignalError(msg)
    require_finite_non_empty(measured, "measured")
    if measured.shape[0] != reference.shape[0]:
        msg = (
            f"measured has {measured.shape[0]} samples but reference has {reference.shape[0]}; "
            "they must be sample-synchronous and equally long"
        )
        raise InvalidSignalError(msg)

    channels = measured.reshape(measured.shape[0], -1)
    n_fft = reference.shape[0]
    x = np.fft.rfft(reference)
    power = np.abs(x) ** 2
    max_power = float(np.max(power))
    if max_power == 0.0:
        msg = "reference is silent; nothing to divide by"
        raise InvalidSignalError(msg)
    freqs_hz = np.fft.rfftfreq(n_fft, d=1.0 / fs_hz)
    eps = regularisation_weights(freqs_hz, regularisation) * max_power
    y = np.fft.rfft(channels, axis=0)
    values: NDArray[np.complex128] = y * (np.conj(x) / (power + eps))[:, np.newaxis]
    return TransferFunction(freqs_hz=freqs_hz, values=values, fs_hz=fs_hz, n_fft=n_fft)


def impulse_response(tf: TransferFunction) -> NDArray[np.float64]:
    """Return the impulse responses of a transfer function, shape ``(n_fft, n_channels)``.

    Circular: a delay longer than ``n_fft`` wraps around, so the recording must be long enough.
    """
    ir: NDArray[np.float64] = np.fft.irfft(tf.values, n=tf.n_fft, axis=0)
    return ir
