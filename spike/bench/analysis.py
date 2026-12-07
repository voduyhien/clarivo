"""Analysis of one recorded run: transfer functions against the loopback, delays, quality figures.

Every measured channel is divided by the loopback (``dsp.transfer.transfer_function``), so the
DVS -> Tesira Dante path and the loopback block drop out (ADR-0010, B17). The circular IR is
then cut before the region where the sweep's harmonic distortion products land (Farina 2000:
the k-th harmonic IR appears ``L·ln k`` before the linear one, i.e. at the end of the circular
IR), and the linear part alone gives H(f), the delay and the peak-to-noise ratio.

The cut keeps a window just before time 0 (the end of the circular IR): the regularisation is
a zero-phase band-pass around the sweep band, so the IR rings before its main peak, at the
lowest frequencies for a long time. On the simulated bench, cutting that pre-ringing biased the
band levels below 500 Hz by up to 0.34 dB. The window is half the distance to the 2nd harmonic,
which lies ``L·ln 2`` before time 0, so the harmonics stay outside it. The 2nd harmonic's own
reverberant tail reaches into the window: at ``0.5·L·ln 2`` after its onset it has decayed by
``60 · 0.5·L·ln 2 / RT60`` dB (30 dB for a 5 s full-band sweep at RT60 = 0.5 s, 15 dB at 1 s),
on top of the harmonic's own level below the fundamental. Use longer sweeps in reverberant rooms.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.bands import band_levels_db, third_octave_bands
from clarivo.dsp.delay import estimate_delay_s
from clarivo.dsp.quality import (
    ir_peak_to_noise_db,
    level_spread_db,
    peak_dbfs,
    spread_summary_db,
)
from clarivo.dsp.sweep import ExponentialSweep
from clarivo.dsp.transfer import Regularisation, impulse_response, transfer_function

# Harmonics up to this order are cut from the end of the circular IR, so they reach neither H
# nor the PNR noise window (which ends where the cut begins). The k-th lies L·ln k before time 0;
# above the 20th order a loudspeaker's distortion at measurement level is assumed to be below the
# noise floor (an assumption, not measured: check the harmonic IR on the bench).
HARMONIC_GUARD_ORDER: Final = 20
# Share of the gap between time 0 and the 2nd harmonic (L·ln 2) kept before time 0 as linear
# pre-ringing: the middle of the gap, as far as possible from both.
PRE_RINGING_SHARE: Final = 0.5
# A recording peak at or above this level is reported as possible clipping.
CLIP_WARNING_DBFS: Final = -1.0
# Below this PNR a channel is reported as carrying no signal. A noise-only IR of N samples has
# max²/mean² of about 2·ln N (Gaussian extreme value): 13.9 dB for N = 2e5, the linear IR of a
# 5 s sweep; empty inputs on the Scarlett bench gave 12-13 dB (2026-12-06). 20 dB keeps 6 dB
# above that; the noisiest real measurement that day still had 43 dB.
NO_SIGNAL_PNR_DB: Final = 20.0
# Below this PNR the report warns of a high noise floor. Working target of the dry run
# (spike/README.md), not yet a decision: Hiển to confirm the figure for the Phase 1 bench.
PNR_TARGET_DB: Final = 60.0
# A run whose recording peak exceeds the median of the other runs by more than this, at the same
# stimulus level, is reported as a possible noise event. On an unchanged path the peaks agree
# within 0.1 dB (bench, 2026-12-07: -19.5, -19.5 dBFS). To raise the peak by 3 dB, a noise event
# must reach about -7.7 dB re the sweep peak if it coincides with it in time and sign
# (1 + 0.41 = 10^(3/20)), or about +3 dB if it happens at another moment. A heuristic: quieter
# events go unseen, and a real change of the path (e.g. a body in the way) moves the peak too.
NOISE_EVENT_RISE_DB: Final = 3.0
# A run's peak can only stand out against at least one other run.
_MIN_RUNS_TO_COMPARE: Final = 2


@dataclass(frozen=True, slots=True)
class RunAnalysis:
    """Results of one run for every measured channel (columns follow ``channel_names``).

    Attributes:
        channel_names: Measured channels (loopback excluded).
        freqs_hz: Frequency axis of ``values``.
        values: H(f) of the linear IR (harmonic region zeroed, full circular length), complex
            FS/FS ratio against the loopback.
        linear_ir: Linear part of each IR as saved to WAV: the pre-ringing window, then the
            causal part; time 0 (the loopback) is at sample ``time_zero_sample``.
        time_zero_sample: Index of time 0 in ``linear_ir``.
        delay_s: Delay of each channel after the loopback (IR peak, decision 1.1-Q4); negative
            when the channel arrives before the loopback.
        pnr_db: Peak-to-noise ratio of each linear IR; the SNR of the report
            (decision task-1.3 Q3).
        peak_dbfs: Peak of each raw recording, loopback first then ``channel_names``.
        loopback_delay_s: Delay of the loopback against the played stimulus (DVS round trip).
    """

    channel_names: tuple[str, ...]
    freqs_hz: NDArray[np.float64]
    values: NDArray[np.complex128]
    linear_ir: NDArray[np.float64]
    delay_s: NDArray[np.float64]
    pnr_db: NDArray[np.float64]
    peak_dbfs: NDArray[np.float64]
    loopback_delay_s: float
    time_zero_sample: int


def linear_ir_length(n_samples: int, sweep: ExponentialSweep) -> int:
    """Samples of the circular IR kept as causal linear response (before the harmonic region)."""
    guard = math.ceil(sweep.rate_s * math.log(HARMONIC_GUARD_ORDER) * sweep.fs_hz)
    n_linear = n_samples - guard
    if n_linear <= 0:
        msg = "recording too short to separate the linear IR from the harmonics"
        raise ValueError(msg)
    return n_linear


def pre_ringing_length(sweep: ExponentialSweep) -> int:
    """Samples before time 0 (end of the circular IR) kept as part of the linear response."""
    return math.floor(PRE_RINGING_SHARE * sweep.rate_s * math.log(2.0) * sweep.fs_hz)


def window_linear(ir: NDArray[np.float64], n_linear: int, n_pre: int) -> NDArray[np.float64]:
    """Zero the harmonic region of a circular IR, keeping ``n_pre`` samples before time 0."""
    windowed = ir.copy()
    windowed[n_linear : ir.shape[0] - n_pre] = 0.0
    return windowed


def signed_delay_s(linear_ir: NDArray[np.float64], time_zero_sample: int, fs_hz: float) -> float:
    """Delay of the IR peak relative to time 0, negative when the peak lies before time 0.

    A channel whose path has less latency than the loopback peaks in the pre-ringing window
    (decision 1.1-Q4: delay = IR peak). Searching ``linear_ir`` (pre-ringing window, then the
    causal part) keeps that peak before time 0 instead of reading it as almost a full period.

    Args:
        linear_ir: One channel of ``RunAnalysis.linear_ir``.
        time_zero_sample: Index of time 0 in ``linear_ir``.
        fs_hz: Sample rate.

    Returns:
        Delay in seconds; negative if the channel arrives before the loopback. Valid while the
        peak lies more than the sinc half-width (64 samples) inside ``linear_ir``: its two ends
        are not neighbours in time, but ``estimate_delay_samples`` wraps its window around them.
    """
    return estimate_delay_s(linear_ir, fs_hz) - time_zero_sample / fs_hz


def analyse_run(
    recording: NDArray[np.float64],
    *,
    played: NDArray[np.float64],
    channel_names: tuple[str, ...],
    sweep: ExponentialSweep,
    noise_window_s: float,
) -> RunAnalysis:
    """Analyse one run.

    Args:
        recording: Shape ``(n, 1 + n_channels)``; column 0 is the loopback.
        played: The stimulus exactly as played (same length ``n``), for the loopback delay.
        channel_names: Names of columns 1.. of ``recording``.
        sweep: The sweep that was played (band and rate).
        noise_window_s: Noise window at the end of the linear IR, for the PNR.

    Returns:
        The analysis of the run.
    """
    fs = sweep.fs_hz
    regularisation = Regularisation(band_hz=(sweep.f_start_hz, sweep.f_end_hz))
    loopback = recording[:, 0]
    measured = recording[:, 1:]
    n_linear = linear_ir_length(recording.shape[0], sweep)

    full_ir = impulse_response(transfer_function(measured, loopback, fs, regularisation))
    n_pre = pre_ringing_length(sweep)
    ir = window_linear(full_ir, n_linear, n_pre)
    loopback_ir = window_linear(
        impulse_response(transfer_function(loopback, played, fs, regularisation)), n_linear, n_pre
    )

    values: NDArray[np.complex128] = np.fft.rfft(ir, axis=0)
    linear_ir = np.concatenate([full_ir[full_ir.shape[0] - n_pre :], full_ir[:n_linear]])
    return RunAnalysis(
        channel_names=channel_names,
        freqs_hz=np.fft.rfftfreq(ir.shape[0], d=1.0 / fs),
        values=values,
        linear_ir=linear_ir,
        time_zero_sample=n_pre,
        delay_s=np.array(
            [signed_delay_s(linear_ir[:, k], n_pre, fs) for k in range(linear_ir.shape[1])]
        ),
        pnr_db=np.array(
            [
                # On linear_ir, so a channel ahead of the loopback keeps its peak (pre-ringing
                # window); the noise window is still the end of the causal part.
                ir_peak_to_noise_db(linear_ir[:, k], fs_hz=fs, noise_window_s=noise_window_s)
                for k in range(linear_ir.shape[1])
            ]
        ),
        peak_dbfs=peak_dbfs(recording),
        loopback_delay_s=estimate_delay_s(loopback_ir[:, 0], fs),
    )


def peak_rise_db(peaks_dbfs: NDArray[np.float64]) -> NDArray[np.float64]:
    """Recording peak of each run minus the median peak of the other runs.

    Args:
        peaks_dbfs: Peaks per run along axis 0 (any further axes are independent channels).

    Returns:
        Same shape; zeros when there are fewer than two runs.
    """
    n_runs = peaks_dbfs.shape[0]
    rise = np.zeros_like(peaks_dbfs, dtype=np.float64)
    if n_runs < _MIN_RUNS_TO_COMPARE:
        return rise
    for k in range(n_runs):
        others = np.delete(peaks_dbfs, k, axis=0)
        rise[k] = peaks_dbfs[k] - np.median(others, axis=0)
    return rise


@dataclass(frozen=True, slots=True)
class Repeatability:
    """Run-to-run spread (max - min over runs) of |H| per channel, summarised over a band.

    Attributes:
        third_octave_max_db: Largest spread over the one-third-octave bands.
        third_octave_p95_db: 95th percentile of the spread over the bands.
        narrow_max_db: Largest spread over the FFT bins (no smoothing).
        narrow_p95_db: 95th percentile of the spread over the bins.
    """

    third_octave_max_db: NDArray[np.float64]
    third_octave_p95_db: NDArray[np.float64]
    narrow_max_db: NDArray[np.float64]
    narrow_p95_db: NDArray[np.float64]


def repeatability(runs: Sequence[RunAnalysis], band_hz: tuple[float, float]) -> Repeatability:
    """Spread of |H| between repeated runs of the same measurement, per channel.

    Args:
        runs: At least two runs with the same frequency axis and channels.
        band_hz: Band to summarise over (the report band, 200 Hz - 8 kHz by default).

    Returns:
        Maximum and 95th-percentile spread, in one-third octaves and per FFT bin.
    """
    bands = third_octave_bands(*band_hz)
    freqs = runs[0].freqs_hz
    in_band = (freqs >= band_hz[0]) & (freqs <= band_hz[1])
    third = np.stack([band_levels_db(run.values, run.freqs_hz, bands) for run in runs])
    narrow = np.stack([20.0 * np.log10(np.abs(run.values[in_band])) for run in runs])
    third_max, third_p95 = spread_summary_db(level_spread_db(third))
    narrow_max, narrow_p95 = spread_summary_db(level_spread_db(narrow))
    return Repeatability(
        third_octave_max_db=third_max,
        third_octave_p95_db=third_p95,
        narrow_max_db=narrow_max,
        narrow_p95_db=narrow_p95,
    )
