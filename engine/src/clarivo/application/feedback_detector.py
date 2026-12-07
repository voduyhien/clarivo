"""Feedback detector: trips the SafetyGuard when the loop rings (task 1.5).

Part of the SafetyGuard duties (CLAUDE.md §6); runs on the recorded blocks and calls
``SafetyGuard.trip()`` (ADR-0016). It is fed the microphone channels (M23 and lobes) block by
block, from one thread (see "Threads" below).

Four rules, per channel (``dsp.feedback``); any one trips:

1. **Ceiling:** any sample at or above ``ceiling_dbfs``, or any non-finite sample, trips at once.
2. **Growing peak:** in the latest frame a local maximum inside ``band_hz`` stands at least
   ``min_prominence_db`` above the band median, and over the last ``growth_window_s`` its level
   (the highest of its bin and the two neighbours, so a slight drift is followed) fits a rising
   straight line in dB: a rise of at least ``min_rise_db`` across the window with a correlation of
   at least ``min_correlation``. Feedback above threshold grows exponentially, a line in dB.
3. **New sustained peak:** a bin (with its neighbours) stays at least ``new_peak_rise_db`` above
   its own level in the baseline for ``sustain_s``. The baseline is the mean level of each bin
   over the first ``baseline_s`` fed. This catches what rule 2 misses: a growth slower than
   ``min_rise_db`` per window, and a howl held steady by a zone limiter below the ceiling. It is
   the inter-frame persistence criterion of feedback suppressors (T. van Waterschoot and
   M. Moonen, "Fifty years of acoustic feedback control", Proc. IEEE 99(2), 2011, §V-A).
4. **Peak in the baseline:** when the baseline is complete, a bin standing at least
   ``baseline_max_prominence_db`` above the median of its own +-1/3 octave neighbourhood (the
   Hann main lobe, +-2 bins, left out) trips.
   Rule 3 is blind to a howl that is already there while the baseline is taken (a prediction
   more than 10 dB wrong, so the ring-out's first level already rings and a limiter holds it):
   that howl is part of the baseline. The loop is therefore expected well below threshold during
   the baseline (the ring-out starts 10 dB under the prediction), and this rule refuses a
   baseline that is not. A steady tone in the room (a fan whine, mains hum at 50/100 Hz) trips it
   too: the safe side, but the ring-out cannot start until the tone is gone or out of the band.

Measured on a simulated loop (``tests/unit/loop_fixtures.py``: 34 ms delay, 1 kHz resonance,
threshold at 0 dB, -60 dBFS room noise), with the baseline taken at -10 dB and the gain then
raised in 0.5 dB steps of 3 s: over 200 runs (40 seeds x 5 positions of the threshold within a
step) the detector tripped with the gain between -0.5 and +0.7 dB of the threshold, no run
missed; an independent review on other seeds saw down to -0.9 dB. These are statistics of one
simulated loop, not bounds. Early trips come from the build-up of the resonance after a gain
step close to the threshold (rule 2, occasionally rule 3); late ones from the growth just above
it, slower than one window can see. Both stay inside the 2 dB gate. Held 14 s at -0.5 dB or
lower, no run tripped. In the baseline, a stable loop's resonance stands 2 dB above its
neighbourhood at -10 dB and 9 dB at -1 dB; noise (white, pink, brown, high- or low-passed)
about 2 dB. ``test_feedback_detector`` pins these.

Known limits:

- A howl held by a limiter at about the room-noise level (simulated: limiter at the noise RMS,
  the howl 15-20 dB above the noise in its bin) can be missed by every rule: not by rule 3 (under
  20 dB), and by rule 4 only when the comb of a loop near unity lifts the whole neighbourhood
  (4 of 16 seeds missed when the howl predates the detector, 7 of 16 when it builds up during
  the baseline). Such a howl is harmless to speakers and ears, but the ring-out would report a
  wrong threshold. The ring-out therefore assumes the zone limiters do not act (B16); with a
  limiter set at 0.002 or more above the noise RMS rule 4 caught 16 of 16 seeds.
- A steady tone that starts after the baseline (a fan, a whistle) trips rule 3, and one present
  during the baseline trips rule 4; both only stop the ring-out.
- The band median is a global floor, so rule 2 sees high-frequency peaks later under pink-ish
  noise; rules 3 and 4 compare each bin with itself or its neighbourhood and do not have this
  bias.
- The detector mutes nothing: whoever owns the loop (Tesira ``CL_Master`` over the safety TTP
  connection, or a software loop) must react to the trip.

Threads: ``feed`` does one FFT per hop for all channels (about 1 ms per 1024-sample block at 8
channels, 6 ms at 64 on a laptop). Running it inside a PortAudio callback holds the GIL for that
long; the audio adapter should hand blocks to a worker thread through a queue and keep its own
E-STOP check on every block (ADR-0016).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.application.errors import InvalidDetectorInputError
from clarivo.application.safety import SafetyGuard
from clarivo.dsp.feedback import frame_levels_db, growth_fit, hann_window, peak_frequency_hz

_DB_PER_DECADE_AMPLITUDE: Final = 20.0
_BLOCK_NDIM: Final = 2
_MIN_WINDOW_FRAMES: Final = 3
_MIN_N_FFT: Final = 2
# A peak is followed over its own bin and this many bins on each side.
_TRACK_HALF_WIDTH_BINS: Final = 1


class DetectionKind(Enum):
    """What tripped the detector."""

    GROWING_PEAK = "growing peak"
    NEW_SUSTAINED_PEAK = "new sustained peak"
    PEAK_IN_BASELINE = "peak in the baseline"
    LEVEL_CEILING = "level ceiling"
    NON_FINITE = "non-finite sample"


@dataclass(frozen=True, slots=True)
class Detection:
    """One detection.

    Attributes:
        kind: Which rule tripped.
        channel: Zero-based channel of the block.
        frequency_hz: Interpolated peak frequency; ``nan`` for the ceiling and non-finite rules.
        growth_db_per_s: Fitted growth rate (growing peak only); ``nan`` otherwise.
        level_dbfs: Peak level in the latest frame, or sample peak (ceiling); ``nan`` for a
            non-finite sample.
    """

    kind: DetectionKind
    channel: int
    frequency_hz: float
    growth_db_per_s: float
    level_dbfs: float


@dataclass(frozen=True, slots=True)
class FeedbackDetectorSettings:
    """Detector parameters; see the module docstring for the rules.

    Attributes:
        n_fft: Frame and FFT length in samples.
        hop_samples: Samples between frames, ``1 <= hop_samples <= n_fft``.
        min_prominence_db: Growing peak: level above the band median.
        min_rise_db: Growing peak: rise of the fitted line across the growth window.
        growth_window_s: Growing peak: time over which the growth is fitted.
        min_correlation: Growing peak: Pearson correlation of level with time, in (0, 1].
        ceiling_dbfs: Sample peak that trips at once, ``<= 0``.
        band_hz: Band where peaks are searched.
        max_candidates: Growing peak: most prominent peaks checked per frame and channel.
        baseline_s: New sustained peak: time at the start that sets each bin's baseline.
        new_peak_rise_db: New sustained peak: level above the bin's baseline.
        sustain_s: New sustained peak: time it must stay there.
        baseline_max_prominence_db: Peak in the baseline: level above the median of the bin's
            +-1/3 octave neighbourhood that trips.
    """

    n_fft: int
    hop_samples: int
    min_prominence_db: float
    min_rise_db: float
    growth_window_s: float
    min_correlation: float
    ceiling_dbfs: float
    band_hz: tuple[float, float]
    max_candidates: int
    baseline_s: float
    new_peak_rise_db: float
    sustain_s: float
    baseline_max_prominence_db: float

    def __post_init__(self) -> None:
        checks = [
            (self.n_fft >= _MIN_N_FFT, f"n_fft must be >= {_MIN_N_FFT}, got {self.n_fft}"),
            (
                1 <= self.hop_samples <= self.n_fft,
                f"hop_samples must be in [1, n_fft], got {self.hop_samples}",
            ),
            (self.min_prominence_db > 0.0, "min_prominence_db must be > 0"),
            (self.min_rise_db > 0.0, "min_rise_db must be > 0"),
            (self.growth_window_s > 0.0, "growth window must be > 0 s"),
            (0.0 < self.min_correlation <= 1.0, "min_correlation must be in (0, 1]"),
            (self.ceiling_dbfs <= 0.0, "ceiling_dbfs must be <= 0 dBFS"),
            (0.0 <= self.band_hz[0] < self.band_hz[1], f"invalid band {self.band_hz}"),
            (self.max_candidates >= 1, "max_candidates must be >= 1"),
            (self.baseline_s > 0.0, "baseline_s must be > 0"),
            (self.new_peak_rise_db > 0.0, "new_peak_rise_db must be > 0"),
            (self.sustain_s > 0.0, "sustain_s must be > 0"),
            (self.baseline_max_prominence_db > 0.0, "baseline_max_prominence_db must be > 0"),
        ]
        for ok, msg in checks:
            if not ok:
                raise InvalidDetectorInputError(msg)


# PENDING-DECISION(task-1.5, Q3): detector parameters. 4096-sample frames (85 ms at 48 kHz,
# 11.7 Hz bins) every 1024 samples (21 ms). Growing peak: 12 dB above the band median, rising
# by 6 dB or more over 1 s along a line (r >= 0.95). New sustained peak: 20 dB above its 2 s
# baseline for 2 s. Peak in the baseline: 15 dB over its +-1/3 octave neighbourhood (simulated
# loop: 9 dB for a stable loop at -1 dB, noise 2 dB; a limiter-held howl is caught unless held
# at about the room-noise level, see "Known limits").
# Ceiling -20 dBFS on every microphone channel; a loud event in the room can trip it, which only
# stops the ring-out (the safe direction).
DEFAULT_DETECTOR_SETTINGS: Final = FeedbackDetectorSettings(
    n_fft=4_096,
    hop_samples=1_024,
    min_prominence_db=12.0,
    min_rise_db=6.0,
    growth_window_s=1.0,
    min_correlation=0.95,
    ceiling_dbfs=-20.0,
    band_hz=(50.0, 16_000.0),
    max_candidates=8,
    baseline_s=2.0,
    new_peak_rise_db=20.0,
    sustain_s=2.0,
    baseline_max_prominence_db=15.0,
)


# Half-width of the neighbourhood a baseline bin is compared with (rule 4): wide enough that a
# narrow howl does not raise its own median, narrow enough that the slope of pink-ish room noise
# (3 dB per octave) moves the median by at most 1 dB.
_NEIGHBOURHOOD_HALF_OCTAVES: Final = 1 / 3
# Bins on each side of the peak left out of its neighbourhood: the Hann main lobe is 4 bins wide
# (+-2 bins), so a tone's own leakage would otherwise raise the median it is compared with.
_MAIN_LOBE_HALF_BINS: Final = 2
# Fewest bins in the neighbourhood on each side beyond the main lobe, so a low-frequency bin is
# still compared with some noise.
_MIN_NEIGHBOURHOOD_BINS: Final = 2
# Fewest FFT bins the detection band must hold (a peak and its two neighbours).
_MIN_BAND_BINS: Final = 3


def _frames_in(duration_s: float, frame_period_s: float) -> int:
    return max(1, round(duration_s / frame_period_s))


class FeedbackDetector:
    """Streams microphone blocks and trips the guard on feedback.

    Not thread-safe itself: feed it from one thread at a time. The trip it causes is thread-safe.
    """

    def __init__(
        self,
        guard: SafetyGuard,
        *,
        fs_hz: float,
        n_channels: int,
        settings: FeedbackDetectorSettings = DEFAULT_DETECTOR_SETTINGS,
    ) -> None:
        """Create a detector with an empty history and no baseline yet.

        Raises:
            InvalidDetectorInputError: If the sample rate or channel count is invalid, the
                growth window holds fewer than three frames, or the band fewer than three FFT
                bins.
        """
        if not (math.isfinite(fs_hz) and fs_hz > 0.0) or n_channels < 1:
            msg = f"need fs_hz > 0 and n_channels >= 1, got {fs_hz!r}, {n_channels}"
            raise InvalidDetectorInputError(msg)
        period_s = settings.hop_samples / fs_hz
        n_window = 1 + round(settings.growth_window_s / period_s)
        if n_window < _MIN_WINDOW_FRAMES:
            msg = f"growth window {settings.growth_window_s} s holds fewer than 3 frames"
            raise InvalidDetectorInputError(msg)
        self._guard = guard
        self._n_channels = n_channels
        self._settings = settings
        self._period_s = period_s
        self._window = hann_window(settings.n_fft)
        freqs = np.fft.rfftfreq(settings.n_fft, d=1.0 / fs_hz)
        self._freqs_hz = freqs
        self._band = np.flatnonzero((freqs >= settings.band_hz[0]) & (freqs <= settings.band_hz[1]))
        if self._band.size < _MIN_BAND_BINS:
            msg = (
                f"band {settings.band_hz} Hz holds {self._band.size} FFT bins of "
                f"{fs_hz / settings.n_fft:.1f} Hz, need at least {_MIN_BAND_BINS}"
            )
            raise InvalidDetectorInputError(msg)
        n_bins = freqs.size
        self._pending = np.zeros((0, n_channels))
        # Ring buffer of the last n_window frames: (n_window, n_channels, n_bins).
        self._history = np.zeros((n_window, n_channels, n_bins))
        self._next = 0
        self._filled = 0
        self._n_baseline = _frames_in(settings.baseline_s, period_s)
        self._baseline_sum = np.zeros((n_channels, n_bins))
        self._baseline_count = 0
        self._n_sustain = _frames_in(settings.sustain_s, period_s)
        self._above = np.zeros((n_channels, n_bins), dtype=np.int64)
        self._detection: Detection | None = None

    @property
    def detection(self) -> Detection | None:
        """The detection that tripped the guard, or None."""
        return self._detection

    @property
    def baseline_ready(self) -> bool:
        """True once ``baseline_s`` has been fed and checked (rule 4); rule 3 is then active."""
        return self._baseline_count >= self._n_baseline

    def feed(self, block: NDArray[np.float64]) -> Detection | None:
        """Analyse one block, shape ``(n_samples, n_channels)``; trip the guard on feedback.

        Returns:
            The detection (also on every later call), or None.

        Raises:
            InvalidDetectorInputError: If the block has the wrong shape.
        """
        if self._detection is not None:
            return self._detection
        if block.ndim != _BLOCK_NDIM or block.shape[1] != self._n_channels:
            msg = f"block must have shape (n, {self._n_channels}) channels, got {block.shape}"
            raise InvalidDetectorInputError(msg)
        detection = self._check_samples(block)
        if detection is None:
            self._pending = np.concatenate([self._pending, block])
        n_fft, hop = self._settings.n_fft, self._settings.hop_samples
        while detection is None and self._pending.shape[0] >= n_fft:
            levels = frame_levels_db(self._pending[:n_fft], self._window)
            self._pending = self._pending[hop:]
            detection = self._add_frame(levels)
        if detection is not None:
            self._trip(detection)
        return detection

    def _check_samples(self, block: NDArray[np.float64]) -> Detection | None:
        if block.size == 0:
            return None
        finite = np.isfinite(block)
        if not np.all(finite):
            channel = int(np.flatnonzero(~np.all(finite, axis=0))[0])
            return Detection(DetectionKind.NON_FINITE, channel, math.nan, math.nan, math.nan)
        peaks = np.max(np.abs(block), axis=0)
        channel = int(np.argmax(peaks))
        peak = float(peaks[channel])
        if peak == 0.0:
            return None
        level = _DB_PER_DECADE_AMPLITUDE * math.log10(peak)
        if level < self._settings.ceiling_dbfs:
            return None
        return Detection(DetectionKind.LEVEL_CEILING, channel, math.nan, math.nan, level)

    def _add_frame(self, levels: NDArray[np.float64]) -> Detection | None:
        self._history[self._next] = levels
        self._next = (self._next + 1) % self._history.shape[0]
        self._filled = min(self._filled + 1, self._history.shape[0])
        if not self.baseline_ready:
            self._baseline_sum += levels
            self._baseline_count += 1
            if self._baseline_count == self._n_baseline:
                detection = self._check_baseline()
                if detection is not None:
                    return detection
        else:
            detection = self._check_new_peak(levels)
            if detection is not None:
                return detection
        if self._filled == self._history.shape[0]:
            return self._check_growth(levels)
        return None

    @staticmethod
    def _with_neighbours(levels: NDArray[np.float64]) -> NDArray[np.float64]:
        """Highest level of each bin and its neighbours (along the last axis)."""
        result = levels.copy()
        result[..., 1:] = np.maximum(result[..., 1:], levels[..., :-1])
        result[..., :-1] = np.maximum(result[..., :-1], levels[..., 1:])
        return result

    def _check_new_peak(self, levels: NDArray[np.float64]) -> Detection | None:
        baseline = self._baseline_sum / self._baseline_count
        excess = self._with_neighbours(levels) - baseline
        above = excess >= self._settings.new_peak_rise_db
        self._above = np.where(above, self._above + 1, 0)
        in_band = self._above[:, self._band]
        if int(np.max(in_band)) < self._n_sustain:
            return None
        channel, index = np.unravel_index(int(np.argmax(in_band)), in_band.shape)
        k = self._local_peak(levels[channel], int(self._band[index]))
        return Detection(
            kind=DetectionKind.NEW_SUSTAINED_PEAK,
            channel=int(channel),
            frequency_hz=peak_frequency_hz(levels[channel], k, self._freqs_hz),
            growth_db_per_s=math.nan,
            level_dbfs=float(levels[channel, k]),
        )

    def _check_baseline(self) -> Detection | None:
        baseline = self._baseline_sum / self._baseline_count
        freqs = self._freqs_hz
        ratio = 2.0**_NEIGHBOURHOOD_HALF_OCTAVES
        low = np.searchsorted(freqs, freqs[self._band] / ratio, side="left")
        high = np.searchsorted(freqs, freqs[self._band] * ratio, side="right")
        reach = _MAIN_LOBE_HALF_BINS + _MIN_NEIGHBOURHOOD_BINS
        low = np.minimum(low, self._band - reach).clip(0)
        high = np.maximum(high, self._band + reach + 1)
        medians = np.stack(
            [
                np.median(
                    np.concatenate(
                        [
                            baseline[:, lo : max(k - _MAIN_LOBE_HALF_BINS, lo)],
                            baseline[:, k + _MAIN_LOBE_HALF_BINS + 1 : hi],
                        ],
                        axis=1,
                    ),
                    axis=1,
                )
                for k, lo, hi in zip(self._band, low, high, strict=True)
            ],
            axis=1,
        )
        prominence = baseline[:, self._band] - medians
        channel, index = np.unravel_index(int(np.argmax(prominence)), prominence.shape)
        if float(prominence[channel, index]) < self._settings.baseline_max_prominence_db:
            return None
        k = self._local_peak(baseline[channel], int(self._band[index]))
        return Detection(
            kind=DetectionKind.PEAK_IN_BASELINE,
            channel=int(channel),
            frequency_hz=peak_frequency_hz(baseline[channel], k, freqs),
            growth_db_per_s=math.nan,
            level_dbfs=float(baseline[channel, k]),
        )

    @staticmethod
    def _local_peak(spectrum: NDArray[np.float64], k: int) -> int:
        """The highest of bin k and its neighbours, so the interpolation sits on a maximum."""
        low = max(k - _TRACK_HALF_WIDTH_BINS, 0)
        high = min(k + _TRACK_HALF_WIDTH_BINS + 1, spectrum.size)
        return low + int(np.argmax(spectrum[low:high]))

    def _check_growth(self, latest: NDArray[np.float64]) -> Detection | None:
        settings = self._settings
        n_window = self._history.shape[0]
        chronological = (self._next + np.arange(n_window)) % n_window
        for channel in range(self._n_channels):
            spectrum = latest[channel]
            floor = float(np.median(spectrum[self._band]))
            for k in self._candidates(spectrum, floor):
                low, high = max(k - _TRACK_HALF_WIDTH_BINS, 0), k + _TRACK_HALF_WIDTH_BINS + 1
                track = np.max(self._history[chronological, channel, low:high], axis=1)
                slope, r = growth_fit(track, frame_period_s=self._period_s)
                rise = slope * (n_window - 1) * self._period_s
                if rise >= settings.min_rise_db and r >= settings.min_correlation:
                    return Detection(
                        kind=DetectionKind.GROWING_PEAK,
                        channel=channel,
                        frequency_hz=peak_frequency_hz(spectrum, k, self._freqs_hz),
                        growth_db_per_s=slope,
                        level_dbfs=float(spectrum[k]),
                    )
        return None

    def _candidates(self, spectrum: NDArray[np.float64], floor_db: float) -> list[int]:
        band = self._band
        inner = band[(band > 0) & (band < spectrum.size - 1)]
        is_peak = (spectrum[inner] >= spectrum[inner - 1]) & (
            spectrum[inner] >= spectrum[inner + 1]
        )
        prominent = inner[
            is_peak & (spectrum[inner] - floor_db >= self._settings.min_prominence_db)
        ]
        order = np.argsort(spectrum[prominent])[::-1]
        return [int(k) for k in prominent[order][: self._settings.max_candidates]]

    def _trip(self, detection: Detection) -> None:
        self._detection = detection
        if detection.kind is DetectionKind.NON_FINITE:
            reason = f"feedback detector: non-finite sample on channel {detection.channel}"
        elif detection.kind is DetectionKind.LEVEL_CEILING:
            reason = (
                f"feedback detector: channel {detection.channel} at "
                f"{detection.level_dbfs:.1f} dBFS, above the {self._settings.ceiling_dbfs:g} "
                "dBFS ceiling"
            )
        elif detection.kind is DetectionKind.PEAK_IN_BASELINE:
            reason = (
                f"feedback detector: channel {detection.channel}, "
                f"{detection.frequency_hz:.0f} Hz already stands out while the baseline is "
                "taken; the loop may be ringing already"
            )
        elif detection.kind is DetectionKind.NEW_SUSTAINED_PEAK:
            reason = (
                f"feedback detector: channel {detection.channel}, "
                f"{detection.frequency_hz:.0f} Hz held "
                f"{self._settings.new_peak_rise_db:g} dB above its baseline"
            )
        else:
            reason = (
                f"feedback detector: channel {detection.channel}, "
                f"{detection.frequency_hz:.0f} Hz growing at "
                f"{detection.growth_db_per_s:.1f} dB/s"
            )
        self._guard.trip(reason)
