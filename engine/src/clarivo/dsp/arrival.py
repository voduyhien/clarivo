"""First arrival time and polarity of the direct sound in a measured IR.

Decision 1.1-Q4 takes a path's *delay* from the IR peak (``dsp.delay``). The peak is the
strongest arrival, which in a room is not always the first one; line check and the precedence
(Haas) analysis need the first arrival instead. It is found here on the IR's envelope (magnitude
of the analytic signal): the first time the envelope reaches a threshold below its maximum (the
onset rule of ISO 3382-1:2009 §A.3.4, clause to verify, as in ``dsp.decay``; on the envelope so
an oscillating IR does not cross late on a zero crossing), then the top of the envelope within
0.5 ms after that crossing. Taking the top rather than the crossing removes a bias: a
band-limited pulse's envelope crosses -20 dB well before the pulse itself (0.14 ms for a pulse
band-limited to 50 Hz-16 kHz), and that bias would depend on each path's
bandwidth. Two arrivals less than 0.5 ms apart are taken as one.

The polarity of the direct sound is the sign of the largest excursion in a short window around
that arrival, after a zero-phase band-pass. A loudspeaker's IR is not a symmetric pulse, so the
sign alone does not say "correct" or "inverted"; it is meant for *comparing* channels with the
same kind of loudspeaker (line check, decision L1 of task 2.6).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

import numpy as np
import scipy.signal as sps
from numpy.typing import NDArray

from clarivo.dsp.errors import (
    InsufficientDynamicRangeError,
    InvalidParameterError,
    InvalidSignalError,
)
from clarivo.dsp.signals import require_finite_1d, require_valid_sample_rate

# Threshold below the envelope maximum that marks the first arrival: 20 dB, the onset threshold of
# ISO 3382-1:2009 §A.3.4 (clause to verify, as in dsp.decay).
DEFAULT_ARRIVAL_THRESHOLD_DB: Final = -20.0
# The arrival threshold is kept at least this far above the largest envelope value of the noise
# tail: the part searched (pre-ringing window, delay, the IR) is longer than the noise tail, so
# its own noise peaks can be higher. Measured on a pulse 10 ms after time 0 behind a 7200-sample
# pre-ringing window, 1 s causal part, 0.5 s noise tail, 200 trials per PNR (task 2.6 review):
#   margin 6 dB: PNR 20 dB -> 2 wrong arrivals, 32 refused; 22 dB and above -> none;
#   margin 8 dB: PNR 20 dB -> 0 wrong, 182 refused; 22 dB -> 0 wrong, 30 refused; 25 dB and
#   above -> all found.
# A wrong arrival is worse than a refusal (line check would report a correct channel as
# mis-wired), so 8 dB.
NOISE_MARGIN_DB: Final = 8.0
# Window after the threshold crossing in which the top of the first arrival is looked for. The
# envelope of a band-limited pulse has ripples up to about -17 dB a few samples before its top
# (measured on a pulse band-limited to 50 Hz-16 kHz), so the first local maximum is not the top.
# Arrivals closer than this (a 0.17 m path difference) are taken as one.
_ARRIVAL_PEAK_WINDOW_S: Final = 0.0005
# Band in which the polarity is read: where small voice-lift loudspeakers and the MXA920 both
# work well, and narrow enough that low-frequency ringing and high-frequency comb filtering do not
# decide the sign (proposal L1 of task 2.6, to be checked on the bench).
DEFAULT_POLARITY_BAND_HZ: Final = (200.0, 2000.0)
# Butterworth order of that band-pass, applied forward and backward (zero phase).
_POLARITY_FILTER_ORDER: Final = 4
# Window around the first arrival in which the direct sound's sign is read: from a quarter of a
# period of the band's top frequency before (the zero-phase filter spreads the pulse both ways)
# to 1 ms after. 1 ms is a 0.34 m longer path: the earliest reflections in a voice-lift room,
# off a desk at a seat (ear 0.45 m above the desk top: the bounce adds about 0.3-0.9 m depending
# on the angle) or off the ceiling next to an MXA920, arrive about 1-3 ms after the direct sound.
# A reflection inside the window can only win if it is stronger than the direct sound.
_POLARITY_WINDOW_BEFORE_S: Final = 0.000125
_POLARITY_WINDOW_AFTER_S: Final = 0.001


# Direct-sound level: band and window. 500 Hz-4 kHz is where speech intelligibility lives and
# where a small loudspeaker is well behaved; the window runs from 0.5 ms before the arrival
# (the zero-phase filter spreads the pulse both ways) to 2 ms after, before the first
# reflections of a ceiling loudspeaker at a seat (see the polarity window).
DIRECT_LEVEL_BAND_HZ: Final = (500.0, 4000.0)
# Butterworth order of the level band-pass, applied forwards and backwards (zero phase).
_DIRECT_LEVEL_FILTER_ORDER: Final = 4
_DIRECT_LEVEL_BEFORE_S: Final = 0.0005
_DIRECT_LEVEL_AFTER_S: Final = 0.002


@dataclass(frozen=True, slots=True)
class Polarity:
    """Sign of the direct sound.

    Attributes:
        sign: +1 if the largest excursion in the window is positive, -1 if negative.
        dominance_db: ``20·log10(largest excursion of that sign / largest of the other sign)``;
            small values (a few dB) mean the sign is not clear. It does not tell a signal from
            noise (band-limited noise reaches 14 dB in a window this short): decide that from
            the PNR first.
    """

    sign: int
    dominance_db: float

    def __post_init__(self) -> None:
        if self.sign not in (1, -1):
            msg = f"sign must be +1 or -1, got {self.sign!r}"
            raise InvalidParameterError(msg)


def first_arrival_s(
    ir: NDArray[np.float64],
    *,
    fs_hz: float,
    noise_window_s: float,
    time_zero_sample: int = 0,
    threshold_db: float = DEFAULT_ARRIVAL_THRESHOLD_DB,
) -> float:
    """Time of the first arrival in an IR, relative to time 0.

    The threshold is ``threshold_db`` below the envelope maximum, raised if needed to
    ``NOISE_MARGIN_DB`` above the largest envelope value of the noise (the last
    ``noise_window_s`` of the IR, as in ``dsp.quality.ir_peak_to_noise_db``), so a noise peak
    before the direct sound is never taken for it.

    Args:
        ir: Impulse response, 1-D, e.g. one channel of ``LinearIr.samples``.
        fs_hz: Sample rate.
        noise_window_s: Length of the IR's tail that holds noise only: the room must have
            decayed into the noise before it (window >= 2 x RT60, CLAUDE.md §4).
        time_zero_sample: Index of time 0 in ``ir``.
        threshold_db: Level below the envelope maximum that counts as an arrival (< 0).

    Returns:
        Seconds from time 0 to the top of the envelope within 0.5 ms after its first threshold
        crossing, interpolated with a parabola; negative before time 0.

    Raises:
        InvalidSignalError: If the IR is not 1-D, not finite, or silent.
        InvalidParameterError: If ``fs_hz``, ``noise_window_s`` or ``threshold_db`` is invalid.
        InsufficientDynamicRangeError: If the IR's peak is less than ``NOISE_MARGIN_DB`` above
            the noise envelope, so no arrival can be told from the noise.
    """
    require_finite_1d(ir, "ir")
    require_valid_sample_rate(fs_hz)
    if not (math.isfinite(threshold_db) and threshold_db < 0.0):
        msg = f"threshold_db must be finite and < 0, got {threshold_db!r}"
        raise InvalidParameterError(msg)
    n_noise = round(noise_window_s * fs_hz) if math.isfinite(noise_window_s) else 0
    if not (0 < n_noise < ir.shape[0]):
        msg = f"noise_window_s must be > 0 and shorter than the IR, got {noise_window_s!r}"
        raise InvalidParameterError(msg)
    envelope = np.abs(sps.hilbert(ir))
    peak = float(np.max(envelope))
    if peak == 0.0:
        msg = "the IR is silent, so it has no arrival"
        raise InvalidSignalError(msg)
    noise_level = float(np.max(envelope[-n_noise:])) * 10.0 ** (NOISE_MARGIN_DB / 20.0)
    level = max(peak * 10.0 ** (threshold_db / 20.0), noise_level)
    if level >= peak:
        msg = (
            f"the IR's peak is less than {NOISE_MARGIN_DB} dB above the noise envelope; "
            "its arrival cannot be told from the noise"
        )
        raise InsufficientDynamicRangeError(msg)
    # The top of the envelope within a short window after the first threshold crossing.
    crossing = int(np.argmax(envelope >= level))
    stop = min(envelope.shape[0], crossing + math.ceil(_ARRIVAL_PEAK_WINDOW_S * fs_hz) + 1)
    index = crossing + int(np.argmax(envelope[crossing:stop]))
    position = float(index)
    if 0 < index < envelope.shape[0] - 1:
        # Vertex of the parabola through the top three envelope samples, kept within half a
        # sample: at the window's edge the envelope may still be rising and the vertex would
        # extrapolate.
        before, top, after = (float(v) for v in envelope[index - 1 : index + 2])
        curvature = before - 2.0 * top + after
        if curvature < 0.0:
            offset = 0.5 * (before - after) / curvature
            position += min(max(offset, -0.5), 0.5)
    return (position - time_zero_sample) / fs_hz


def direct_polarity(
    ir: NDArray[np.float64],
    *,
    fs_hz: float,
    arrival_s: float,
    time_zero_sample: int = 0,
    band_hz: tuple[float, float] = DEFAULT_POLARITY_BAND_HZ,
) -> Polarity:
    """Sign of the direct sound, read around its first arrival after a zero-phase band-pass.

    Args:
        ir: Impulse response, 1-D.
        fs_hz: Sample rate.
        time_zero_sample: Index of time 0 in ``ir``.
        arrival_s: First arrival relative to time 0, from ``first_arrival_s``.
        band_hz: Band-pass applied before reading the sign.

    Returns:
        The sign and how clearly it stands out.

    Raises:
        InvalidSignalError: If the IR is not 1-D, not finite, or silent.
        InvalidParameterError: If the band or the arrival is invalid.
    """
    require_finite_1d(ir, "ir")
    require_valid_sample_rate(fs_hz)
    low_hz, high_hz = band_hz
    if not (0.0 < low_hz < high_hz < fs_hz / 2.0):
        msg = f"band_hz must satisfy 0 < low < high < fs_hz / 2, got {band_hz!r}"
        raise InvalidParameterError(msg)
    centre = time_zero_sample + arrival_s * fs_hz
    if not (math.isfinite(centre) and 0.0 <= centre < ir.shape[0]):
        msg = f"arrival_s {arrival_s!r} lies outside the IR"
        raise InvalidParameterError(msg)
    sos = sps.butter(_POLARITY_FILTER_ORDER, band_hz, btype="bandpass", fs=fs_hz, output="sos")
    filtered = sps.sosfiltfilt(sos, ir)
    start = max(0, math.floor(centre - _POLARITY_WINDOW_BEFORE_S * fs_hz))
    stop = min(ir.shape[0], math.ceil(centre + _POLARITY_WINDOW_AFTER_S * fs_hz) + 1)
    window = filtered[start:stop]
    positive = float(np.max(window, initial=0.0))
    negative = float(-np.min(window, initial=0.0))
    if positive == negative == 0.0:
        msg = "the IR is silent around its arrival"
        raise InvalidSignalError(msg)
    sign = 1 if positive >= negative else -1
    strong, weak = max(positive, negative), min(positive, negative)
    dominance_db = math.inf if weak == 0.0 else 20.0 * math.log10(strong / weak)
    return Polarity(sign=sign, dominance_db=dominance_db)


def direct_sound_level_db(
    ir: NDArray[np.float64],
    *,
    fs_hz: float,
    arrival_s: float,
    time_zero_sample: int = 0,
) -> float:
    """Level of the direct sound: RMS around its arrival, 500 Hz-4 kHz, in dB re 1.

    Line check compares outputs with it (decision L2 of task 2.6): unlike the level of the
    whole IR, it falls off as 1/r and is not raised by the room's reverberant field.

    Args:
        ir: Impulse response, 1-D.
        fs_hz: Sample rate.
        arrival_s: First arrival relative to time 0, from ``first_arrival_s``.
        time_zero_sample: Index of time 0 in ``ir``.

    Returns:
        ``20·log10`` of the RMS from 0.5 ms before to 2 ms after the arrival, after a
        zero-phase band-pass; ``-inf`` for silence.

    Raises:
        InvalidSignalError: If the IR is not 1-D or not finite.
        InvalidParameterError: If the arrival lies outside the IR.
    """
    require_finite_1d(ir, "ir")
    require_valid_sample_rate(fs_hz)
    centre = time_zero_sample + arrival_s * fs_hz
    if not (math.isfinite(centre) and 0.0 <= centre < ir.shape[0]):
        msg = f"arrival_s {arrival_s!r} lies outside the IR"
        raise InvalidParameterError(msg)
    sos = sps.butter(
        _DIRECT_LEVEL_FILTER_ORDER, DIRECT_LEVEL_BAND_HZ, btype="bandpass", fs=fs_hz, output="sos"
    )
    filtered = sps.sosfiltfilt(sos, ir)
    start = max(0, math.floor(centre - _DIRECT_LEVEL_BEFORE_S * fs_hz))
    stop = min(ir.shape[0], math.ceil(centre + _DIRECT_LEVEL_AFTER_S * fs_hz) + 1)
    rms = float(np.sqrt(np.mean(filtered[start:stop] ** 2)))
    return 20.0 * math.log10(rms) if rms > 0.0 else -math.inf
