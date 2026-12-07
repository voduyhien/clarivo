"""Spectral tools for detecting acoustic feedback: framed spectra, growth fit, peak frequency.

Feedback in a closed loop whose gain just exceeds 1 is a narrow peak whose level rises
exponentially, i.e. along a straight line in dB, at ``20·log10 |λ| / τ`` dB/s for a loop gain
``|λ|`` and loop delay ``τ``. The detector (``application.feedback_detector``) looks for a
prominent narrow peak whose level fits a rising straight line; these are its pure building
blocks.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.signals import read_only, require_finite_1d, require_valid_sample_rate

_DB_PER_DECADE_AMPLITUDE: Final = 20.0
# Floor for the level of a silent bin, so a zero spectrum gives a finite dB value.
_SILENT_LEVEL: Final = 1e-12
_MIN_FRAMES_FOR_FIT: Final = 2
_MIN_N_FFT: Final = 2
_ONE_SIDED: Final = 2.0


@dataclass(frozen=True, slots=True, eq=False)
class FrameSpectra:
    """Short-time spectra of one channel.

    Attributes:
        freqs_hz: Bin centres, shape ``(n_fft // 2 + 1,)``.
        levels_db: Peak level of each bin in dBFS, shape ``(n_frames, n_bins)``: a sine of
            amplitude A on a bin centre reads ``20·log10 A``.
        frame_period_s: Time between frames (hop / fs).
    """

    freqs_hz: NDArray[np.float64]
    levels_db: NDArray[np.float64]
    frame_period_s: float


def frame_spectra_db(
    signal: NDArray[np.float64], *, fs_hz: float, n_fft: int, hop: int
) -> FrameSpectra:
    """Hann-windowed short-time spectra, amplitude-calibrated to the peak of a sine.

    Frames start at sample ``k·hop`` and are complete (a trailing partial frame is dropped).

    Args:
        signal: Mono signal, at least ``n_fft`` samples.
        fs_hz: Sample rate.
        n_fft: Frame and FFT length.
        hop: Samples between frame starts, ``1 <= hop``.

    Raises:
        InvalidSignalError: If the signal is shorter than one frame, not 1-D or not finite.
        InvalidParameterError: If ``fs_hz``, ``n_fft`` or ``hop`` is invalid.
    """
    require_valid_sample_rate(fs_hz)
    if n_fft < _MIN_N_FFT:
        msg = f"n_fft must be >= {_MIN_N_FFT}, got {n_fft}"
        raise InvalidParameterError(msg)
    if hop < 1:
        msg = f"hop must be >= 1, got {hop}"
        raise InvalidParameterError(msg)
    require_finite_1d(signal, "signal")
    if signal.size < n_fft:
        msg = f"signal has {signal.size} samples, fewer than one frame of {n_fft}"
        raise InvalidSignalError(msg)
    window = np.hanning(n_fft + 1)[:-1]  # periodic Hann, exact on bin centres
    n_frames = 1 + (signal.size - n_fft) // hop
    starts = np.arange(n_frames) * hop
    frames = signal[starts[:, None] + np.arange(n_fft)[None, :]] * window
    magnitude = np.abs(np.fft.rfft(frames, axis=1)) * (_ONE_SIDED / float(np.sum(window)))
    levels = _DB_PER_DECADE_AMPLITUDE * np.log10(np.maximum(magnitude, _SILENT_LEVEL))
    return FrameSpectra(
        freqs_hz=read_only(np.fft.rfftfreq(n_fft, d=1.0 / fs_hz)),
        levels_db=read_only(levels),
        frame_period_s=hop / fs_hz,
    )


def growth_fit(levels_db: NDArray[np.float64], *, frame_period_s: float) -> tuple[float, float]:
    """Least-squares straight line through successive levels of one bin.

    Args:
        levels_db: Level of one bin in successive frames, at least two.
        frame_period_s: Time between frames.

    Returns:
        ``(slope_db_per_s, r)``: the slope and the Pearson correlation of level with time
        (1 for a perfect rise); both 0 for a constant level.

    Raises:
        InvalidParameterError: If fewer than two frames are given or the period is not positive.
    """
    if levels_db.size < _MIN_FRAMES_FOR_FIT:
        msg = f"growth fit needs at least {_MIN_FRAMES_FOR_FIT} frames, got {levels_db.size}"
        raise InvalidParameterError(msg)
    if not frame_period_s > 0.0:
        msg = f"frame_period_s must be > 0, got {frame_period_s!r}"
        raise InvalidParameterError(msg)
    t = np.arange(levels_db.size) * frame_period_s
    dt = t - t.mean()
    dl = levels_db - levels_db.mean()
    spread_l = float(np.sqrt(np.sum(dl**2)))
    if spread_l == 0.0:
        return 0.0, 0.0
    slope = float(np.sum(dt * dl) / np.sum(dt**2))
    r = float(np.sum(dt * dl) / (np.sqrt(np.sum(dt**2)) * spread_l))
    return slope, r


def peak_frequency_hz(
    levels_db: NDArray[np.float64], k: int, freqs_hz: NDArray[np.float64]
) -> float:
    """Frequency of the peak at bin ``k``, by quadratic interpolation of the dB levels.

    Source: J. O. Smith, "Spectral Audio Signal Processing", 2011, "Quadratic Interpolation of
    Spectral Peaks".

    Args:
        levels_db: One frame of ``FrameSpectra.levels_db``.
        k: Bin of the local maximum.
        freqs_hz: Bin centres.

    Returns:
        Interpolated frequency; the bin centre at either end of the axis.
    """
    if k <= 0 or k >= levels_db.size - 1:
        return float(freqs_hz[k])
    left, centre, right = levels_db[k - 1], levels_db[k], levels_db[k + 1]
    curvature = left - 2.0 * centre + right
    offset = 0.0 if curvature == 0.0 else 0.5 * (left - right) / curvature
    return float(freqs_hz[k] + offset * (freqs_hz[1] - freqs_hz[0]))
