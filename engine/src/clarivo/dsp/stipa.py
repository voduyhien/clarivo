"""STIPA: test signal and analysis for the speech transmission index (direct method).

Source: IEC 60268-16:2020 Annex B (values of edition 4, 2011; clause numbers and any change in
edition 5 TO VERIFY, decision file ``docs/decisions/2026-12-10-task-2.2-open-questions.md``).

**Signal.** For each of the seven STI octave bands, pink noise limited to one half-octave around
the band centre, at the relative level of the male speech spectrum, with its intensity modulated
by two frequencies at once:

    ``I_k(t) ∝ 1 + m·(sin 2πF_k1·t - sin 2πF_k2·t)``, ``m = 0.55``

(the amplitude is the square root). Every pair has ``F2 = 5·F1``, so the envelope is
``1 + m·(sin x - sin 5x)``, whose minimum is +0.0014: it never goes negative, and the clip
at zero in the code is only a guard. This module only builds the array: playing it goes
through ``SafetyGuard`` (task 2.6, CLAUDE.md §6).

**Analysis.** Each octave band of the recording is selected with a steep FFT mask over the
whole recording, then squared. Proposal S10: a 6th-order Butterworth band leaks the louder
carrier of the band below and reads a direct recording as STI ~0.88 instead of ~0.99. The
mask is circular although a recording does not wrap round; the effect stays within the tested
tolerances. The depth of the intensity modulation at each ``F`` is
``2·|sum I·e^(-j2πFt)| / sum I`` over one window per band holding whole periods of both of its
frequencies, divided by ``m = 0.55`` and capped at 1. The STI then follows
``clarivo.dsp.sti``, with masking and threshold only when the band levels are known.
"""

from __future__ import annotations

import math
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.signals import require_finite_1d, require_valid_sample_rate
from clarivo.dsp.sti import (
    MALE_SPEECH_RELATIVE_DB,
    STI_BANDS,
    StiResult,
    sti_from_modulation_indices,
    sti_from_mtf,
)

# IEC 60268-16 Annex B (TO VERIFY): two modulation frequencies per band, 125 Hz .. 8 kHz.
STIPA_MODULATION_FREQS_HZ: Final = (
    (1.6, 8.0),
    (1.0, 5.0),
    (0.63, 3.15),
    (2.0, 10.0),
    (1.25, 6.25),
    (0.8, 4.0),
    (2.5, 12.5),
)
# IEC 60268-16 Annex B (TO VERIFY): intensity modulation depth of each frequency.
STIPA_MODULATION_DEPTH: Final = 0.55
# IEC 60268-16 Annex B (TO VERIFY): each carrier spans one half-octave around the band centre.
CARRIER_HALF_WIDTH_OCTAVES: Final = 0.25
# Proposal S5: 25 s of signal, -12 dB re full-scale peak (the sweep's convention); the playback
# level is set by SafetyGuard (task 2.6).
STIPA_DEFAULT_DURATION_S: Final = 25.0
STIPA_DEFAULT_PEAK_DBFS: Final = -12.0
# IEC 60268-16 Annex B (TO VERIFY): shortest recording analysed, after any settling time.
STIPA_MIN_ANALYSIS_S: Final = 15.0
# Nyquist frequency as a fraction of the sample rate: the highest carrier edge (signal) and the
# upper edge of the 8 kHz octave (analysis) must lie below it.
_NYQUIST_FRACTION: Final = 0.5


def stipa_signal(
    *,
    fs_hz: float,
    duration_s: float = STIPA_DEFAULT_DURATION_S,
    seed: int,
    peak_dbfs: float = STIPA_DEFAULT_PEAK_DBFS,
    modulated: bool = True,
) -> NDArray[np.float64]:
    """Build the STIPA test signal (an array only; never played from here).

    Args:
        fs_hz: Sample rate; the 8 kHz carrier reaches 9.5 kHz.
        duration_s: Length in seconds, > 0.
        seed: Seed of the noise carriers, for a reproducible signal.
        peak_dbfs: Peak level of the result, dB re full scale, <= 0.
        modulated: ``False`` gives the same carriers without modulation (a reference noise).

    Returns:
        The signal, ``round(duration_s·fs_hz)`` samples.

    Raises:
        InvalidParameterError: If a parameter is out of range or the sample rate is too low.
    """
    require_valid_sample_rate(fs_hz)
    if not (math.isfinite(duration_s) and duration_s > 0.0):
        msg = f"duration_s must be finite and > 0, got {duration_s!r}"
        raise InvalidParameterError(msg)
    if not (math.isfinite(peak_dbfs) and peak_dbfs <= 0.0):
        msg = f"peak_dbfs must be finite and <= 0, got {peak_dbfs!r}"
        raise InvalidParameterError(msg)
    _require_below_nyquist(STI_BANDS[-1].center_hz * 2.0**CARRIER_HALF_WIDTH_OCTAVES, fs_hz)
    n = round(duration_s * fs_hz)
    rng = np.random.default_rng(seed)
    freqs = np.fft.rfftfreq(n, 1.0 / fs_hz)
    t_s = np.arange(n) / fs_hz
    out = np.zeros(n)
    for band, (f1, f2), relative_db in zip(
        STI_BANDS, STIPA_MODULATION_FREQS_HZ, MALE_SPEECH_RELATIVE_DB, strict=True
    ):
        lower = band.center_hz * 2.0**-CARRIER_HALF_WIDTH_OCTAVES
        upper = band.center_hz * 2.0**CARRIER_HALF_WIDTH_OCTAVES
        inside = (freqs >= lower) & (freqs <= upper)
        spectrum = np.zeros(freqs.size, dtype=np.complex128)
        white = np.fft.rfft(rng.standard_normal(n))
        spectrum[inside] = white[inside] / np.sqrt(freqs[inside])  # pink: power ∝ 1/f
        carrier = np.fft.irfft(spectrum, n)
        carrier *= 10.0 ** (relative_db / 20.0) / math.sqrt(float(np.mean(carrier**2)))
        if modulated:
            envelope = 1.0 + STIPA_MODULATION_DEPTH * (
                np.sin(2.0 * np.pi * f1 * t_s) - np.sin(2.0 * np.pi * f2 * t_s)
            )
            carrier = carrier * np.sqrt(np.maximum(envelope, 0.0))
        out += carrier
    result: NDArray[np.float64] = out * (10.0 ** (peak_dbfs / 20.0) / float(np.max(np.abs(out))))
    return result


def stipa_modulation_indices(
    recording: NDArray[np.float64], *, fs_hz: float, settle_s: float = 0.0
) -> NDArray[np.float64]:
    """Measured modulation indices of a STIPA recording, normalised to the signal's depth.

    Args:
        recording: Recorded STIPA signal (microphone channel).
        fs_hz: Sample rate.
        settle_s: Seconds skipped at the start, >= 0. For a room recording skip at least the
            latency plus about one reverberation time, so the reverberant field has built up
            (1.5·T in the task 2.2 tests); 0 suits only a signal analysed directly.

    Returns:
        Indices ``m`` in ``[0, 1]``, shape ``(7, 2)``: band by modulation frequency.

    Raises:
        InvalidSignalError: If the recording is invalid, silent in a band, or shorter than
            ``STIPA_MIN_ANALYSIS_S`` after ``settle_s``.
        InvalidParameterError: If the sample rate is invalid or too low for the 8 kHz band, or
            ``settle_s`` is invalid.
    """
    require_finite_1d(recording, "recording")
    require_valid_sample_rate(fs_hz)
    _require_below_nyquist(STI_BANDS[-1].upper_hz, fs_hz)
    if not (math.isfinite(settle_s) and settle_s >= 0.0):
        msg = f"settle_s must be finite and >= 0, got {settle_s!r}"
        raise InvalidParameterError(msg)
    analysed = recording[round(settle_s * fs_hz) :]
    if analysed.size < STIPA_MIN_ANALYSIS_S * fs_hz:
        msg = (
            f"STIPA needs at least {STIPA_MIN_ANALYSIS_S:g} s after settling, "
            f"got {analysed.size / fs_hz:.1f} s"
        )
        raise InvalidSignalError(msg)
    spectrum = np.fft.rfft(analysed)
    freqs = np.fft.rfftfreq(analysed.size, 1.0 / fs_hz)
    rows = []
    for band, pair in zip(STI_BANDS, STIPA_MODULATION_FREQS_HZ, strict=True):
        selected = np.where((freqs >= band.lower_hz) & (freqs <= band.upper_hz), spectrum, 0.0)
        intensity = np.fft.irfft(selected, analysed.size) ** 2
        rows.append(_modulation_depths(intensity, fs_hz, pair, band.center_hz))
    return np.minimum(np.array(rows, dtype=np.float64) / STIPA_MODULATION_DEPTH, 1.0)


def stipa_sti(
    recording: NDArray[np.float64],
    *,
    fs_hz: float,
    settle_s: float = 0.0,
    band_levels_dbspl: NDArray[np.float64] | None = None,
) -> StiResult:
    """STI of a STIPA recording.

    Args:
        recording: Recorded STIPA signal.
        fs_hz: Sample rate.
        settle_s: Seconds skipped at the start, >= 0.
        band_levels_dbspl: Measured level of each STI band (signal plus noise), dB SPL, shape
            ``(7,)``; when given, auditory masking and the reception threshold are applied.
            ``None`` skips them (an uncalibrated recording).

    Returns:
        STI, MTI per band and the modulation indices.

    Raises:
        InvalidSignalError: See ``stipa_modulation_indices``; also for invalid band levels.
        InvalidParameterError: If the sample rate or ``settle_s`` is invalid.
    """
    indices = stipa_modulation_indices(recording, fs_hz=fs_hz, settle_s=settle_s)
    if band_levels_dbspl is None:
        return sti_from_modulation_indices(indices)
    # The measured indices already include the noise, so the measured levels count as speech.
    return sti_from_mtf(indices, speech_band_dbspl=band_levels_dbspl)


def _require_below_nyquist(top_hz: float, fs_hz: float) -> None:
    if top_hz >= _NYQUIST_FRACTION * fs_hz:
        msg = f"sample rate {fs_hz:g} Hz too low: the 8 kHz band reaches {top_hz:.0f} Hz"
        raise InvalidParameterError(msg)


def _modulation_depths(
    intensity: NDArray[np.float64], fs_hz: float, pair: tuple[float, float], center_hz: float
) -> list[float]:
    """Intensity modulation depth at both frequencies of a band, over one shared window.

    The window holds a whole number of periods of the lower frequency, rounded to the nearest
    sample; the upper one is an integer multiple of it (``F2 = 5·F1`` in every band), so the
    window holds whole periods of both and neither leaks into the other or into the mean.
    """
    lower_hz = min(pair)
    n = round(math.floor(intensity.size * lower_hz / fs_hz) * fs_hz / lower_hz)
    part = intensity[:n]
    total = float(np.sum(part))
    if total <= 0.0:
        msg = f"the {center_hz:.0f} Hz band of the recording has no energy"
        raise InvalidSignalError(msg)
    t_s = np.arange(n) / fs_hz
    return [
        2.0 * abs(complex(np.dot(np.exp(-2j * np.pi * f_hz * t_s), part))) / total for f_hz in pair
    ]
