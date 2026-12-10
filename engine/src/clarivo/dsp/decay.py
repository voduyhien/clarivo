"""Decay analysis of an impulse response: onset, Schroeder curve, Lundeby truncation, decay times.

Sources:
    - ISO 3382-1:2009, clause 5.3 and Annex A (onset, decay-time evaluation ranges); clause
      numbers to verify against the standard text.
    - ISO 3382-2:2008, Annex B (curvature).
    - M. R. Schroeder, "New method of measuring reverberation time", J. Acoust. Soc. Am. 37,
      1965, pp. 409-412 (backward integration).
    - A. Lundeby, T. E. Vigran, H. Bietz and M. Vorländer, "Uncertainties of measurements in
      room acoustics", Acustica 81, 1995, pp. 344-355 (truncation point and compensation).

All levels are energy levels in dB; all times are in samples unless the name says ``_s``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.errors import (
    InsufficientDynamicRangeError,
    InvalidParameterError,
    InvalidSignalError,
    ResponseTooShortError,
)
from clarivo.dsp.signals import require_finite_1d, require_valid_sample_rate

# ISO 3382-1:2009 A.3.4 (clause to verify): the IR starts where it first rises to 20 dB below
# its maximum.
ONSET_THRESHOLD_DB: Final = -20.0
# ISO 3382-1:2009 clause 5.3: a decay rate becomes a reverberation time by extrapolating to a
# 60 dB decay.
DECAY_RANGE_DB: Final = 60.0

# --- Lundeby et al. 1995, section 4 (the paper gives ranges; Clarivo's choice in each) -------
# Step 1: initial averaging interval, 10-50 ms in the paper.
LUNDEBY_INITIAL_INTERVAL_S: Final = 0.010
# Step 2: the first noise estimate uses the last 10 % of the response.
LUNDEBY_NOISE_TAIL_FRACTION: Final = 0.10
# Step 3: the preliminary decay fit stops 5-10 dB above the noise.
LUNDEBY_PRELIMINARY_ABOVE_NOISE_DB: Final = 10.0
# Step 5: 3-10 averaging intervals per 10 dB of decay.
LUNDEBY_INTERVALS_PER_10_DB: Final = 5
# Step 7: the noise is estimated from 5-10 dB of decay after the crossing point onwards.
LUNDEBY_NOISE_AFTER_CROSSING_DB: Final = 5.0
# Step 8: the late decay is fitted from 5 dB above the noise over 10-20 dB of range.
LUNDEBY_LATE_FIT_ABOVE_NOISE_DB: Final = 5.0
LUNDEBY_LATE_FIT_RANGE_DB: Final = 20.0
# Step 10: iterate until the crossing point moves by less than one interval; 5 iterations are
# enough in practice (the paper reports convergence in a few).
LUNDEBY_MAX_ITERATIONS: Final = 5
# Fewest averaging intervals a response must span to be analysed at all.
MIN_INTERVALS: Final = 10
# Fewest points in any least-squares fit.
MIN_FIT_POINTS: Final = 3
# A fitted line that drops less than this over its evaluation range is flat: least squares on a
# constant curve returns a rounding-size slope of either sign (about 1e-13 dB/s, BLAS-dependent),
# and any real decay drops tens of dB over the range.
MIN_FITTED_DROP_DB: Final = 1e-6


@dataclass(frozen=True, slots=True)
class LundebyResult:
    """Truncation point and compensation of a decay (Lundeby et al. 1995).

    Attributes:
        truncation_samples: Number of samples of the response to integrate (1..len).
        tail_energy: Energy beyond the truncation estimated from the late decay, as a sum of
            squared samples (FS²); added to the Schroeder integral as its compensation term.
        noise_level_db: Background noise, mean energy per sample, in dB re 1.
        late_decay_db_per_s: Slope of the late decay fit, negative.
        inr_db: Impulse-to-noise ratio: level of the preliminary decay line at the start of the
            response minus the noise level (as in the ITA-Toolbox; definition to confirm, A3).
            Always finite. If the response ends before the decay reaches a noise floor (a
            noise-free or too short response), the last part of the decay is taken as the
            "noise", so the INR is the decay range the response actually holds: the ISO 3382
            range checks then still apply, and the compensation term restores the cut tail.
            The late fit then subtracts that "noise" power, which is really the decay's end;
            the known-answer tests show this changes T30 by less than 0.5 %.
    """

    truncation_samples: int
    tail_energy: float
    noise_level_db: float
    late_decay_db_per_s: float
    inr_db: float


def find_onset(ir: NDArray[np.float64], *, threshold_db: float = ONSET_THRESHOLD_DB) -> int:
    """Index of the first sample whose magnitude reaches ``threshold_db`` below the peak.

    Source: ISO 3382-1:2009 A.3.4 (clause to verify).

    Args:
        ir: Impulse response.
        threshold_db: Level re the peak magnitude, < 0.

    Returns:
        Sample index of the onset.

    Raises:
        InvalidSignalError: If the response is empty, not finite, or all zero.
    """
    require_finite_1d(ir, "ir")
    magnitude = np.abs(ir)
    peak = float(np.max(magnitude))
    if peak == 0.0:
        msg = "the impulse response is all zero"
        raise InvalidSignalError(msg)
    return int(np.argmax(magnitude >= peak * 10.0 ** (threshold_db / 20.0)))


def schroeder_decay_db(
    ir: NDArray[np.float64], *, truncation_samples: int, tail_energy: float
) -> NDArray[np.float64]:
    """Schroeder backward-integrated energy decay curve, normalised to 0 dB at the start.

    ``EDC(n) = 10·log10((sum_{n <= m < truncation} h(m)² + tail) / (sum_{m < truncation} h(m)²
    + tail))`` (Schroeder 1965, with the compensation term of Lundeby et al. 1995).

    Args:
        ir: Impulse response from its onset.
        truncation_samples: Number of samples to integrate, ``1 <= truncation_samples <= len(ir)``.
        tail_energy: Energy assumed beyond the truncation, >= 0.

    Returns:
        Decay curve in dB, length ``truncation_samples``.

    Raises:
        InvalidSignalError: If the response is invalid or has no energy.
        InvalidParameterError: If the truncation or tail energy is out of range.
    """
    require_finite_1d(ir, "ir")
    if not 1 <= truncation_samples <= ir.size:
        msg = f"truncation_samples must be in 1..{ir.size}, got {truncation_samples}"
        raise InvalidParameterError(msg)
    if not (math.isfinite(tail_energy) and tail_energy >= 0.0):
        msg = f"tail_energy must be finite and >= 0, got {tail_energy!r}"
        raise InvalidParameterError(msg)
    energy = ir[:truncation_samples] ** 2
    backward = np.cumsum(energy[::-1])[::-1] + tail_energy
    if backward[0] == 0.0:
        msg = "the impulse response has no energy"
        raise InvalidSignalError(msg)
    with np.errstate(divide="ignore"):
        return np.asarray(10.0 * np.log10(backward / backward[0]), dtype=np.float64)


def decay_time_s(
    edc_db: NDArray[np.float64], *, fs_hz: float, start_db: float, end_db: float
) -> float:
    """Reverberation time from a least-squares fit of a decay curve over a level range.

    EDT uses 0 to -10 dB, T20 -5 to -25 dB, T30 -5 to -35 dB (ISO 3382-1:2009 clause 5.3 and
    A.2.2, clauses to verify); the slope is extrapolated to a 60 dB decay.

    Args:
        edc_db: Schroeder decay curve, 0 dB at its first sample.
        fs_hz: Sample rate.
        start_db: Upper end of the evaluation range, <= 0.
        end_db: Lower end of the evaluation range, < ``start_db``.

    Returns:
        Decay time in seconds.

    Raises:
        InvalidParameterError: If the range or sample rate is invalid.
        InsufficientDynamicRangeError: If the curve does not reach ``end_db`` or the fit does
            not decay.
    """
    require_valid_sample_rate(fs_hz)
    if not (start_db <= 0.0 and end_db < start_db):
        msg = f"need end_db < start_db <= 0, got ({start_db}, {end_db})"
        raise InvalidParameterError(msg)
    if edc_db.size == 0 or float(np.min(edc_db)) > end_db:
        msg = f"the decay does not reach {end_db:g} dB"
        raise InsufficientDynamicRangeError(msg)
    first = int(np.argmax(edc_db <= start_db))
    last = int(np.nonzero(edc_db >= end_db)[0][-1])
    if last - first + 1 < MIN_FIT_POINTS:
        msg = f"too few points between {start_db:g} and {end_db:g} dB"
        raise InsufficientDynamicRangeError(msg)
    t_s = np.arange(first, last + 1) / fs_hz
    slope_db_per_s = float(np.polyfit(t_s, edc_db[first : last + 1], 1)[0])
    if -slope_db_per_s * (t_s[-1] - t_s[0]) < MIN_FITTED_DROP_DB:
        msg = "the decay curve does not decay over the evaluation range"
        raise InsufficientDynamicRangeError(msg)
    return -DECAY_RANGE_DB / slope_db_per_s


def curvature_percent(*, t20_s: float, t30_s: float) -> float:
    """Curvature of a decay: ``100 · (T30 / T20 - 1)`` % (ISO 3382-2:2008 Annex B).

    Raises:
        InvalidParameterError: If a time is not finite and positive.
    """
    if not all(math.isfinite(t) and t > 0.0 for t in (t20_s, t30_s)):
        msg = f"decay times must be finite and > 0, got T20={t20_s!r}, T30={t30_s!r}"
        raise InvalidParameterError(msg)
    return 100.0 * (t30_s / t20_s - 1.0)


def lundeby(ir: NDArray[np.float64], *, fs_hz: float) -> LundebyResult:
    """Truncation point and tail compensation of a decay with a noise floor.

    Iterative method of Lundeby et al. 1995, section 4: average the squared response in
    intervals, estimate the noise, fit the decay, find where the decay line meets the noise,
    refine interval length, noise estimate and late-decay fit until the crossing settles. The
    energy the decay would still have after the crossing is returned as the compensation term.

    Args:
        ir: Impulse response from its onset (or a band-filtered one).
        fs_hz: Sample rate.

    Returns:
        The truncation point, compensation term, noise level, late slope and INR.

    Raises:
        InvalidSignalError: If the response is invalid.
        ResponseTooShortError: If the response is too short to analyse.
        InsufficientDynamicRangeError: If no decay above the noise can be found.
    """
    require_finite_1d(ir, "ir")
    require_valid_sample_rate(fs_hz)
    energy = ir**2
    nonzero = np.flatnonzero(energy)
    if nonzero.size == 0:
        msg = "the response has no energy"
        raise InsufficientDynamicRangeError(msg)
    # Exact zeros after the last sample (zero padding, e.g. an exported IR) are not noise: drop
    # them, so padding never lowers the noise estimate.
    energy = energy[: nonzero[-1] + 1]
    n = energy.size
    interval = max(1, round(LUNDEBY_INITIAL_INTERVAL_S * fs_hz))
    if n < MIN_INTERVALS * interval:
        msg = f"the response is too short: {n} samples, need {MIN_INTERVALS * interval}"
        raise ResponseTooShortError(msg)

    # Steps 1-4: preliminary envelope, noise, decay fit and crossing point.
    times, levels = _interval_levels_db(energy, interval)
    noise_db = _level_db(float(np.mean(energy[round((1.0 - LUNDEBY_NOISE_TAIL_FRACTION) * n) :])))
    peak = int(np.argmax(levels))
    stop = _first_below(levels, noise_db + LUNDEBY_PRELIMINARY_ABOVE_NOISE_DB, peak)
    slope, intercept = _fit(times[peak:stop], levels[peak:stop])
    preliminary_intercept = intercept
    crossing = _crossing_samples(noise_db, slope, intercept)

    # Steps 5-10: refine.
    for _ in range(LUNDEBY_MAX_ITERATIONS):
        # Step 5, capped so that a shallow slope still leaves MIN_INTERVALS intervals to fit.
        interval = max(
            1, min(round(10.0 / -slope / LUNDEBY_INTERVALS_PER_10_DB), n // MIN_INTERVALS)
        )
        times, levels = _interval_levels_db(energy, interval)
        noise_start = min(
            crossing + LUNDEBY_NOISE_AFTER_CROSSING_DB / -slope,
            (1.0 - LUNDEBY_NOISE_TAIL_FRACTION) * n,
        )
        noise_power = float(np.mean(energy[max(0, round(noise_start)) :]))
        noise_db = _level_db(noise_power)
        upper = noise_db + LUNDEBY_LATE_FIT_ABOVE_NOISE_DB + LUNDEBY_LATE_FIT_RANGE_DB
        first = max(_peak_index(levels), _first_below(levels, upper, 0))
        last = _first_below(levels, noise_db + LUNDEBY_LATE_FIT_ABOVE_NOISE_DB, first)
        # The envelope is decay plus noise; 5 dB above the noise the noise still adds 1.2 dB and
        # flattens the fitted slope (by ~7 % at a 45 dB floor, found in the task 2.1 review).
        # Fit the decay alone: subtract the noise power (intervals at or below it drop out).
        with np.errstate(divide="ignore", invalid="ignore"):
            decay_levels = 10.0 * np.log10(10.0 ** (levels[first:last] / 10.0) - noise_power)
        slope, intercept = _fit(times[first:last], decay_levels)
        new_crossing = _crossing_samples(noise_db, slope, intercept)
        settled = abs(new_crossing - crossing) < interval
        crossing = new_crossing
        if settled:
            break

    truncation_samples = min(n, max(1, round(crossing)))
    return LundebyResult(
        truncation_samples=truncation_samples,
        tail_energy=_tail_energy(slope, intercept, truncation_samples),
        noise_level_db=noise_db,
        late_decay_db_per_s=slope * fs_hz,
        inr_db=preliminary_intercept - noise_db,
    )


def _peak_index(levels: NDArray[np.float64]) -> int:
    """Index of the highest interval level (the decay is fitted from there on)."""
    return int(np.argmax(levels))


def _interval_levels_db(
    energy: NDArray[np.float64], interval: int
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Mean energy per sample in consecutive intervals, in dB, at the interval centres."""
    n_intervals = energy.size // interval
    blocks = energy[: n_intervals * interval].reshape(n_intervals, interval)
    times = (np.arange(n_intervals) + 0.5) * interval - 0.5
    with np.errstate(divide="ignore"):
        levels = 10.0 * np.log10(np.mean(blocks, axis=1))
    return times.astype(np.float64), np.asarray(levels, dtype=np.float64)


def _level_db(power: float) -> float:
    """Level in dB of a mean energy; > 0 because the region ends on a non-zero sample."""
    return 10.0 * math.log10(power)


def _first_below(levels: NDArray[np.float64], threshold_db: float, start: int) -> int:
    """First index at or after ``start`` whose level is below the threshold (or the length)."""
    below = np.nonzero(levels[start:] < threshold_db)[0]
    return start + int(below[0]) if below.size else levels.size


def _fit(times: NDArray[np.float64], levels: NDArray[np.float64]) -> tuple[float, float]:
    """Least-squares line through (time in samples, level in dB); refuses a non-decay."""
    finite = np.isfinite(levels)  # an all-zero interval has a level of -inf
    if np.count_nonzero(finite) < MIN_FIT_POINTS:
        msg = "too few points above the noise to fit a decay"
        raise InsufficientDynamicRangeError(msg)
    slope, intercept = np.polyfit(times[finite], levels[finite], 1)
    if slope >= 0.0:
        msg = "no decay above the noise"
        raise InsufficientDynamicRangeError(msg)
    return float(slope), float(intercept)


def _crossing_samples(noise_db: float, slope_db: float, intercept_db: float) -> float:
    """Where the fitted line meets the noise; refuses a slope too flat to give a finite point."""
    crossing = (noise_db - intercept_db) / slope_db
    if not math.isfinite(crossing):
        msg = "the decay is too flat to meet the noise floor"
        raise InsufficientDynamicRangeError(msg)
    return crossing


def _tail_energy(slope_db: float, intercept_db: float, truncation_samples: int) -> float:
    """Energy of the fitted exponential from ``truncation`` on: ``p(N) / (1 - exp(-k))``."""
    k = -slope_db * math.log(10.0) / 10.0
    power_at_truncation: float = 10.0 ** ((intercept_db + slope_db * truncation_samples) / 10.0)
    return power_at_truncation / -math.expm1(-k)
