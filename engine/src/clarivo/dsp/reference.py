"""Talker reference R: its time window, the normalisation of D and M by it, and sweep levels.

R is the talker simulator's direct sound, measured by the M23 1 m in front of it on axis and cut
out with a short time window (ADR-0010, decision L15 of task 2.6). Talker paths D and M are
divided by R in the voice-lift band with Tikhonov regularisation (O. Kirkeby and P. A. Nelson,
J. Audio Eng. Soc. 47(7/8), 1999; decision L7), which removes the talker simulator's own response
and the device chain. Only the chain's delay is removed: the 1 m propagation delay is put back,
so the time axis of D̂ and M̂ is acoustic time from the source (decisions V8, L8).

The talker simulator's sensitivity (decision 1.0-Q2) is the A-weighted Leq at 1 m of the Clarivo
sweep played at 0 dBFS peak; it is computed from the windowed R, so it is a free-field level that
does not depend on the room (decision L16).

No smoothing (CLAUDE.md §4): windowing R is a time selection, the division is bin by bin.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.signals import require_finite_1d, require_valid_sample_rate
from clarivo.dsp.sweep import ExponentialSweep, generate_sweep
from clarivo.dsp.transfer import Regularisation, regularisation_weights
from clarivo.dsp.windowing import LinearIr

# Decision L15 (2026-12-11, TO VERIFY on the bench): the window starts this long before the first
# arrival (the top of the direct sound's envelope, dsp.arrival), so the rise of the direct
# sound and the regularised division's pre-ringing are inside it.
WINDOW_BEFORE_ARRIVAL_S: Final = 0.5e-3
# L15: the window ends this long before the first reflection arrives.
REFLECTION_GUARD_S: Final = 0.5e-3
# L15: whatever the room, the window lasts 2 to 5 ms after the arrival. Under 2 ms R would keep
# little below 500 Hz; past 5 ms (1.7 m more path) a table or a person is likely to reflect
# first even if the room model has no surface there.
MIN_WINDOW_AFTER_ARRIVAL_S: Final = 2e-3
MAX_WINDOW_AFTER_ARRIVAL_S: Final = 5e-3
# Half-Hann tapers at the two ends (L15). The rise ends half-way to the arrival, so the direct
# sound itself is untouched; the fall lasts as long as the reflection guard and ends with the
# window, itself that guard before the reflection.
FADE_IN_S: Final = 0.5 * WINDOW_BEFORE_ARRIVAL_S
FADE_OUT_S: Final = REFLECTION_GUARD_S

_DB_AMPLITUDE: Final = 20.0
_DB_POWER: Final = 10.0
_COLUMNS_NDIM: Final = 2


def reference_window_s(reflection_delay_s: float) -> float:
    """How long R's window lasts after the first arrival (decision L15).

    Args:
        reflection_delay_s: Time from the direct sound to the first reflection, >= 0.

    Returns:
        ``reflection_delay_s - REFLECTION_GUARD_S``, kept within ``MIN_WINDOW_AFTER_ARRIVAL_S``
        and ``MAX_WINDOW_AFTER_ARRIVAL_S``. At the minimum, a reflection may fall inside.

    Raises:
        InvalidParameterError: If the delay is negative or not finite.
    """
    if not (math.isfinite(reflection_delay_s) and reflection_delay_s >= 0.0):
        msg = f"reflection_delay_s must be finite and >= 0, got {reflection_delay_s!r}"
        raise InvalidParameterError(msg)
    return min(
        max(reflection_delay_s - REFLECTION_GUARD_S, MIN_WINDOW_AFTER_ARRIVAL_S),
        MAX_WINDOW_AFTER_ARRIVAL_S,
    )


def window_direct_sound(
    ir: NDArray[np.float64],
    *,
    fs_hz: float,
    time_zero_sample: int,
    arrival_s: float,
    length_after_arrival_s: float,
) -> NDArray[np.float64]:
    """Keep only the direct sound of one IR (decision L15).

    The window runs from ``WINDOW_BEFORE_ARRIVAL_S`` before ``arrival_s`` to
    ``length_after_arrival_s`` after it, with a half-Hann rise of ``FADE_IN_S`` and a half-Hann
    fall of ``FADE_OUT_S``; everything outside is set to zero.

    Args:
        ir: One IR (a column of a ``LinearIr``).
        fs_hz: Sample rate.
        time_zero_sample: Index of time 0 in ``ir``.
        arrival_s: First arrival after time 0 (``dsp.arrival.first_arrival_s``).
        length_after_arrival_s: From ``reference_window_s``.

    Returns:
        The windowed IR, same length.

    Raises:
        InvalidSignalError: If the IR is not 1-D and finite.
        InvalidParameterError: If the window does not lie inside the IR.
    """
    require_finite_1d(ir, "ir")
    require_valid_sample_rate(fs_hz)
    start = time_zero_sample + round((arrival_s - WINDOW_BEFORE_ARRIVAL_S) * fs_hz)
    end = time_zero_sample + round((arrival_s + length_after_arrival_s) * fs_hz)
    n_in, n_out = round(FADE_IN_S * fs_hz), round(FADE_OUT_S * fs_hz)
    if not (
        math.isfinite(arrival_s)
        and math.isfinite(length_after_arrival_s)
        and start >= 0
        and start + n_in + n_out <= end <= ir.size
    ):
        msg = (
            f"the window {arrival_s!r} s + {length_after_arrival_s!r} s does not fit in an IR of "
            f"{ir.size} samples with time 0 at {time_zero_sample}"
        )
        raise InvalidParameterError(msg)
    window = np.zeros(ir.size)
    window[start:end] = 1.0
    # Halves of a Hann window of 2n points: from 0 up to (not reaching) 1, and back.
    window[start : start + n_in] = np.hanning(2 * n_in + 1)[:n_in]
    window[end - n_out : end] = np.hanning(2 * n_out + 1)[n_out + 1 :]
    windowed: NDArray[np.float64] = ir * window
    return windowed


def normalise_by_reference(
    measured: LinearIr,
    reference: LinearIr,
    *,
    keep_delay_s: float,
    gain_correction_db: float,
    regularisation: Regularisation,
) -> LinearIr:
    """Divide talker paths by the talker reference R: ``D̂ = D · e^(-j2πf·τ) · g / R``.

    ``D̂ = D·conj(R) / (|R|² + eps)`` with ``eps`` relative to ``max|R|²`` (``dsp.transfer``),
    then delayed by ``keep_delay_s`` (the 1 m propagation delay that R holds and D̂ keeps, V8)
    and scaled by ``gain_correction_db`` (``CL_MeasIn`` gain of R minus that of D, ADR-0010).

    Args:
        measured: Talker paths, one column each, FS/FS against the DVS stimulus.
        reference: Windowed R, one column; same sample rate and time 0 as ``measured``. Shorter
            is zero-padded; longer must be silent past ``measured``'s length.
        keep_delay_s: Delay put back, >= 0 (the reference distance over the speed of sound).
        gain_correction_db: Gain applied to the result.
        regularisation: Band of the division and its regularisation (decision L7).

    Returns:
        Normalised paths, same shape and time 0 as ``measured``: dimensionless, 1 = the free
        field 1 m in front of the talker simulator.

    Raises:
        InvalidSignalError: If the reference does not match the paths, or is silent.
        InvalidParameterError: If the delay or the gain is invalid, or the band reaches Nyquist.
    """
    fs_hz = measured.fs_hz
    zero = measured.time_zero_sample
    if (
        reference.fs_hz != fs_hz
        or reference.time_zero_sample != zero
        or reference.samples.shape[1] != 1
    ):
        msg = (
            "the reference must be one column at the paths' sample rate and time 0, got "
            f"{reference.samples.shape} at {reference.fs_hz:g} Hz, time 0 at "
            f"{reference.time_zero_sample}"
        )
        raise InvalidSignalError(msg)
    if not (math.isfinite(keep_delay_s) and keep_delay_s >= 0.0):
        msg = f"keep_delay_s must be finite and >= 0, got {keep_delay_s!r}"
        raise InvalidParameterError(msg)
    if not math.isfinite(gain_correction_db):
        msg = f"gain_correction_db must be finite, got {gain_correction_db!r}"
        raise InvalidParameterError(msg)
    if regularisation.band_hz[1] >= fs_hz / 2.0:
        msg = f"band {regularisation.band_hz} reaches the Nyquist frequency {fs_hz / 2.0} Hz"
        raise InvalidParameterError(msg)
    n = measured.samples.shape[0]
    r = reference.samples[:, 0]
    if r.size > n:
        if np.any(r[n:] != 0.0):
            msg = f"the reference holds sound past the paths' {n} samples"
            raise InvalidSignalError(msg)
        r = r[:n]
    r = np.pad(r, (0, n - r.size))
    # Time 0 to index 0 on both, so the division leaves the paths' own delays.
    causal_paths = np.roll(measured.samples, -zero, axis=0)
    causal_reference = np.roll(r, -zero)
    spectrum_r = np.fft.rfft(causal_reference)
    power = np.abs(spectrum_r) ** 2
    max_power = float(np.max(power))
    if max_power == 0.0:
        msg = "the reference is silent; nothing to divide by"
        raise InvalidSignalError(msg)
    freqs_hz = np.fft.rfftfreq(n, d=1.0 / fs_hz)
    eps = regularisation_weights(freqs_hz, regularisation) * max_power
    shift = np.exp(-2j * np.pi * freqs_hz * keep_delay_s)
    gain = 10.0 ** (gain_correction_db / _DB_AMPLITUDE)
    inverse = gain * shift * np.conj(spectrum_r) / (power + eps)
    values = np.fft.rfft(causal_paths, axis=0) * inverse[:, np.newaxis]
    normalised = np.roll(np.fft.irfft(values, n=n, axis=0), zero, axis=0)
    return LinearIr(samples=normalised, time_zero_sample=zero, fs_hz=fs_hz)


def sweep_leq_db(
    reference: NDArray[np.float64],
    sweep: ExponentialSweep,
    weighting: Callable[[NDArray[np.float64]], NDArray[np.float64]],
) -> float:
    """Weighted Leq of ``sweep`` at 0 dBFS peak heard through ``reference``.

    The sweep is convolved with the reference (linearly, in the frequency domain), weighted
    with ``weighting`` as a zero-phase gain and averaged over the sweep's duration (decision
    1.0-Q2). The level is ``10·lg`` of the mean square, re a full-scale *peak*: a full-scale sine
    reads -3.01 dB, the convention of ``MicCalibration.reading_dbfs``.

    Args:
        reference: Windowed R (or any IR), FS/FS, sample rate ``sweep.fs_hz``.
        sweep: The Clarivo sweep.
        weighting: ``dsp.weighting.a_weighting_db`` for decision 1.0-Q2.

    Returns:
        The level in dB re full-scale peak at the receiving input.

    Raises:
        InvalidSignalError: If the reference is empty, not 1-D or not finite.
    """
    require_finite_1d(reference, "reference")
    stimulus = generate_sweep(sweep)
    n = stimulus.size + reference.size - 1
    freqs_hz = np.fft.rfftfreq(n, d=1.0 / sweep.fs_hz)
    with np.errstate(divide="ignore"):
        weight = 10.0 ** (weighting(freqs_hz) / _DB_AMPLITUDE)
    heard = np.fft.irfft(np.fft.rfft(stimulus, n) * np.fft.rfft(reference, n) * weight, n=n)
    mean_square = float(np.sum(heard**2)) / stimulus.size
    with np.errstate(divide="ignore"):
        return _DB_POWER * math.log10(mean_square) if mean_square > 0.0 else -math.inf
