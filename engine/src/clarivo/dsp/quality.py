"""Quality figures of a measurement: peak-to-noise ratio, run-to-run spread and peak level.

These are the per-channel figures of the task 1.3 bench report (docs/phases/phase-1-bench-proof.md):
signal-to-noise of each channel, repeatability between consecutive measurements, and a clipping
check of the raw recordings.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.bands import Band, band_levels_db
from clarivo.dsp.delay import estimate_delay_s
from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.signals import (
    require_finite_1d,
    require_finite_non_empty,
    require_valid_sample_rate,
)

# Percentile reported next to the maximum spread: the maximum alone is driven by single bins at
# deep notches, the 95th percentile shows the typical worst case over the band.
SPREAD_PERCENTILE: Final = 95.0
# A repeatability figure needs at least two runs.
MIN_RUNS: Final = 2
# runs_db holds runs along axis 0 and at least one point axis.
_MIN_RUNS_NDIM: Final = 2


def ir_peak_to_noise_db(ir: NDArray[np.float64], *, fs_hz: float, noise_window_s: float) -> float:
    """Peak-to-noise ratio of an impulse response.

    ``PNR = 10·log10(max h² / mean h²_noise)``, the noise being the last ``noise_window_s`` of
    the IR. The caller chooses an IR long enough that the room has decayed into the noise before
    that window (window >= 2 x RT60, CLAUDE.md §4). This is the "peak-to-noise" figure of
    sweep-measurement tools; it is the SNR of the deconvolved IR, not of the raw recording, and
    includes the sweep's processing gain.

    Source: A. Farina, "Simultaneous measurement of impulse response and distortion with a
    swept-sine technique", AES 108th Convention, 2000, §4 (noise floor of the deconvolved IR).

    Args:
        ir: Linear impulse response.
        fs_hz: Sample rate.
        noise_window_s: Length of the noise window at the end of the IR; shorter than the IR.

    Returns:
        PNR in dB; ``inf`` if the noise window is exactly silent.

    Raises:
        InvalidSignalError: If the IR is not finite, 1-D, or is entirely zero.
        InvalidParameterError: If the window is not positive or does not fit in the IR.
    """
    require_finite_1d(ir, "ir")
    require_valid_sample_rate(fs_hz)
    n_noise = round(noise_window_s * fs_hz) if math.isfinite(noise_window_s) else 0
    if not (0 < n_noise < ir.size):
        msg = f"noise_window_s must be > 0 and shorter than the IR, got {noise_window_s!r}"
        raise InvalidParameterError(msg)
    peak_power = float(np.max(ir**2))
    if peak_power == 0.0:
        msg = "ir is silent"
        raise InvalidSignalError(msg)
    noise_power = float(np.mean(ir[-n_noise:] ** 2))
    if noise_power == 0.0:
        return math.inf
    return 10.0 * math.log10(peak_power / noise_power)


def level_spread_db(runs_db: NDArray[np.float64]) -> NDArray[np.float64]:
    """Spread ``max - min`` of levels across repeated runs, per point.

    Args:
        runs_db: Levels in dB, shape ``(n_runs, n_points)`` or ``(n_runs, n_points, n_channels)``;
            points are frequency bins (narrow band) or bands.

    Returns:
        Spread in dB, shape ``runs_db.shape[1:]``.

    Raises:
        InvalidSignalError: If there are fewer than two runs or a level is not finite.
    """
    require_finite_non_empty(runs_db, "runs_db")
    if runs_db.ndim < _MIN_RUNS_NDIM or runs_db.shape[0] < MIN_RUNS:
        msg = f"need at least two runs along axis 0, got shape {runs_db.shape}"
        raise InvalidSignalError(msg)
    spread: NDArray[np.float64] = np.max(runs_db, axis=0) - np.min(runs_db, axis=0)
    return spread


def spread_summary_db(
    spread_db: NDArray[np.float64],
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Summarise a spread over its points: maximum and 95th percentile.

    Args:
        spread_db: Spread in dB from ``level_spread_db``, points along axis 0.

    Returns:
        ``(max_db, p95_db)``, each of shape ``spread_db.shape[1:]`` (scalars as 0-d arrays).

    Raises:
        InvalidSignalError: If a spread is negative or not finite.
    """
    require_finite_non_empty(spread_db, "spread_db")
    if np.any(spread_db < 0.0):
        msg = "spread_db must be >= 0"
        raise InvalidSignalError(msg)
    max_db: NDArray[np.float64] = np.max(spread_db, axis=0)
    p95_db: NDArray[np.float64] = np.percentile(spread_db, SPREAD_PERCENTILE, axis=0)
    return max_db, p95_db


def peak_dbfs(recording: NDArray[np.float64]) -> NDArray[np.float64]:
    """Peak level of each channel of a recording, in dBFS (full scale = 1.0).

    Args:
        recording: Samples, shape ``(n_samples,)`` or ``(n_samples, n_channels)``.

    Returns:
        Peak in dBFS (``-inf`` for a silent channel), shape ``recording.shape[1:]``.

    Raises:
        InvalidSignalError: If the recording is empty or not finite.
    """
    require_finite_non_empty(recording, "recording")
    with np.errstate(divide="ignore"):
        levels: NDArray[np.float64] = 20.0 * np.log10(np.max(np.abs(recording), axis=0))
    return levels


@dataclass(frozen=True, slots=True)
class Repeatability:
    """How much repeated measurements of one path differ (decision L10 of task 2.6).

    Attributes:
        max_spread_db: Largest band-level spread (``max - min`` over the runs) over the bands.
        p95_spread_db: 95th percentile of that spread over the bands.
        delay_spread_s: Spread of the IR-peak delay (decision 1.1-Q4) over the runs.
    """

    max_spread_db: float
    p95_spread_db: float
    delay_spread_s: float


def repeatability(
    runs: NDArray[np.float64], *, fs_hz: float, bands: tuple[Band, ...]
) -> Repeatability:
    """Band-level and delay spread of repeated IRs of one path.

    Levels per band come from the IR's spectrum (``band_levels_db``), unsmoothed; the delay is
    the interpolated IR peak (``dsp.delay``). The IRs start at time 0.

    Args:
        runs: The IRs, shape ``(n_runs, n_samples)``, at least two runs.
        fs_hz: Sample rate.
        bands: Bands the level spread is taken over (e.g. one-third octaves 125 Hz-8 kHz).

    Returns:
        The spreads.

    Raises:
        InvalidSignalError: If there are fewer than two runs, or a run is silent or not finite.
        InvalidParameterError: If a band holds no frequency bin of the IRs.
    """
    require_finite_non_empty(runs, "runs")
    if runs.ndim != _MIN_RUNS_NDIM or runs.shape[0] < MIN_RUNS:
        msg = f"need at least two runs of one IR, shape (n_runs, n_samples), got {runs.shape}"
        raise InvalidSignalError(msg)
    require_valid_sample_rate(fs_hz)
    freqs_hz = np.fft.rfftfreq(runs.shape[1], d=1.0 / fs_hz)
    levels = band_levels_db(np.fft.rfft(runs, axis=1).T, freqs_hz, bands).T
    spread = level_spread_db(levels)
    max_db, p95_db = spread_summary_db(spread)
    delays = [estimate_delay_s(run, fs_hz) for run in runs]
    return Repeatability(
        max_spread_db=float(max_db),
        p95_spread_db=float(p95_db),
        delay_spread_s=float(np.ptp(delays)),
    )
