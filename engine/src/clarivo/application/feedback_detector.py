"""Feedback detector: trips the SafetyGuard on a steadily growing narrow peak (task 1.5).

Part of the SafetyGuard duties (CLAUDE.md §6); runs on the recorded blocks and calls
``SafetyGuard.trip()`` (ADR-0016). It is fed the microphone channels (M23 and lobes) block by
block, from the audio thread or any other.

Rule, per channel (``dsp.feedback``):

1. **Ceiling:** any sample at or above ``ceiling_dbfs`` trips at once, whatever its spectrum.
2. **Growing peak:** in the latest frame, a local maximum inside ``band_hz`` stands at least
   ``min_prominence_db`` above the median level of the band; over the last ``growth_window_s`` its
   level (the highest of its bin and the two neighbours, so a slight drift is followed) fits a
   rising straight line in dB, with a rise of at least ``min_rise_db`` across the window and a
   correlation of at least ``min_correlation``. Feedback just above threshold grows exponentially,
   a straight line in dB; steady tones do not rise, and speech or a level step does not fit a line.

Known limits: a growth slower than ``min_rise_db`` per window is not seen until the gain is
raised further; detection takes at least one window plus one frame after the peak emerges, so
the ceiling is the fast safety net. The detector does not mute anything: whoever owns the loop
(Tesira ``CL_Master`` over the safety TTP connection, or a software loop) must react to the trip.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.application.errors import InvalidDetectorInputError
from clarivo.application.safety import SafetyGuard
from clarivo.dsp.feedback import frame_spectra_db, growth_fit, peak_frequency_hz

_DB_PER_DECADE_AMPLITUDE: Final = 20.0
_SILENT_LEVEL: Final = 1e-12
_BLOCK_NDIM: Final = 2
_MIN_WINDOW_FRAMES: Final = 3
_MIN_N_FFT: Final = 2
# A peak is followed over its own bin and this many bins on each side.
_TRACK_HALF_WIDTH_BINS: Final = 1


class DetectionKind(Enum):
    """What tripped the detector."""

    GROWING_PEAK = "growing peak"
    LEVEL_CEILING = "level ceiling"


@dataclass(frozen=True, slots=True)
class Detection:
    """One detection.

    Attributes:
        kind: Growing peak or level ceiling.
        channel: Zero-based channel of the block.
        frequency_hz: Interpolated peak frequency; ``nan`` for the ceiling.
        growth_db_per_s: Fitted growth rate; ``nan`` for the ceiling.
        level_dbfs: Peak level in the latest frame (growing peak) or sample peak (ceiling).
    """

    kind: DetectionKind
    channel: int
    frequency_hz: float
    growth_db_per_s: float
    level_dbfs: float


@dataclass(frozen=True, slots=True)
class FeedbackDetectorSettings:
    """Detector parameters; see the module docstring for the rule.

    Attributes:
        n_fft: Frame and FFT length in samples.
        hop: Samples between frames, ``1 <= hop <= n_fft``.
        min_prominence_db: Peak level above the band median.
        min_rise_db: Rise of the fitted line across the growth window.
        growth_window_s: Time over which the growth is fitted.
        min_correlation: Pearson correlation of level with time, in (0, 1].
        ceiling_dbfs: Sample peak that trips at once, ``<= 0``.
        band_hz: Band where peaks are searched.
        max_candidates: Most prominent peaks checked per frame and channel.
    """

    n_fft: int
    hop: int
    min_prominence_db: float
    min_rise_db: float
    growth_window_s: float
    min_correlation: float
    ceiling_dbfs: float
    band_hz: tuple[float, float]
    max_candidates: int

    def __post_init__(self) -> None:
        checks = [
            (self.n_fft >= _MIN_N_FFT, f"n_fft must be >= {_MIN_N_FFT}, got {self.n_fft}"),
            (1 <= self.hop <= self.n_fft, f"hop must be in [1, n_fft], got {self.hop}"),
            (self.min_prominence_db > 0.0, "min_prominence_db must be > 0"),
            (self.min_rise_db > 0.0, "min_rise_db must be > 0"),
            (self.growth_window_s > 0.0, "growth window must be > 0 s"),
            (0.0 < self.min_correlation <= 1.0, "min_correlation must be in (0, 1]"),
            (self.ceiling_dbfs <= 0.0, "ceiling_dbfs must be <= 0 dBFS"),
            (0.0 <= self.band_hz[0] < self.band_hz[1], f"invalid band {self.band_hz}"),
            (self.max_candidates >= 1, "max_candidates must be >= 1"),
        ]
        for ok, msg in checks:
            if not ok:
                raise InvalidDetectorInputError(msg)


# PENDING-DECISION(task-1.5, Q3): detector parameters. 4096-sample frames (85 ms at 48 kHz,
# 11.7 Hz bins) every 1024 samples (21 ms); a peak 12 dB above the band median that rises by
# 6 dB or more over 1 s along a line (r >= 0.95). A loop 0.25 dB above unity with a 34 ms delay
# grows at 7.4 dB/s, so it is seen within the first 0.5 dB master step past the threshold. The
# -20 dBFS ceiling stops anything faster before it gets loud; it can also trip on a loud event
# in the room, which only stops the ring-out (the safe direction).
DEFAULT_DETECTOR_SETTINGS: Final = FeedbackDetectorSettings(
    n_fft=4_096,
    hop=1_024,
    min_prominence_db=12.0,
    min_rise_db=6.0,
    growth_window_s=1.0,
    min_correlation=0.95,
    ceiling_dbfs=-20.0,
    band_hz=(50.0, 16_000.0),
    max_candidates=8,
)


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
        """Create a detector with an empty history.

        Raises:
            InvalidDetectorInputError: If the sample rate, channel count or settings do not
                allow a growth window of at least three frames.
        """
        if not (math.isfinite(fs_hz) and fs_hz > 0.0) or n_channels < 1:
            msg = f"need fs_hz > 0 and n_channels >= 1, got {fs_hz!r}, {n_channels}"
            raise InvalidDetectorInputError(msg)
        frame_period_s = settings.hop / fs_hz
        n_window = 1 + round(settings.growth_window_s / frame_period_s)
        if n_window < _MIN_WINDOW_FRAMES:
            msg = f"growth window {settings.growth_window_s} s holds fewer than 3 frames"
            raise InvalidDetectorInputError(msg)
        self._guard = guard
        self._fs_hz = fs_hz
        self._n_channels = n_channels
        self._settings = settings
        self._frame_period_s = frame_period_s
        self._pending = np.zeros((0, n_channels))
        self._history: deque[NDArray[np.float64]] = deque(maxlen=n_window)
        freqs = np.fft.rfftfreq(settings.n_fft, d=1.0 / fs_hz)
        self._freqs_hz = freqs
        self._in_band = (freqs >= settings.band_hz[0]) & (freqs <= settings.band_hz[1])
        self._detection: Detection | None = None

    @property
    def detection(self) -> Detection | None:
        """The detection that tripped the guard, or None."""
        return self._detection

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
        detection = self._check_ceiling(block)
        self._pending = np.concatenate([self._pending, block])
        n_fft, hop = self._settings.n_fft, self._settings.hop
        while detection is None and self._pending.shape[0] >= n_fft:
            frame = self._pending[:n_fft]
            self._pending = self._pending[hop:]
            levels = np.stack(
                [
                    frame_spectra_db(
                        frame[:, c], fs_hz=self._fs_hz, n_fft=n_fft, hop=n_fft
                    ).levels_db[0]
                    for c in range(self._n_channels)
                ]
            )
            self._history.append(levels)
            if len(self._history) == self._history.maxlen:
                detection = self._check_growth()
        if detection is not None:
            self._trip(detection)
        return detection

    def _check_ceiling(self, block: NDArray[np.float64]) -> Detection | None:
        if block.size == 0:
            return None
        peaks = np.max(np.abs(block), axis=0)
        levels = _DB_PER_DECADE_AMPLITUDE * np.log10(np.maximum(peaks, _SILENT_LEVEL))
        channel = int(np.argmax(levels))
        if levels[channel] < self._settings.ceiling_dbfs:
            return None
        return Detection(
            kind=DetectionKind.LEVEL_CEILING,
            channel=channel,
            frequency_hz=math.nan,
            growth_db_per_s=math.nan,
            level_dbfs=float(levels[channel]),
        )

    def _check_growth(self) -> Detection | None:
        history = np.stack(self._history)  # (n_window, n_channels, n_bins)
        settings = self._settings
        band = np.flatnonzero(self._in_band)
        for channel in range(self._n_channels):
            latest = history[-1, channel]
            floor = float(np.median(latest[band]))
            for k in self._candidates(latest, band, floor):
                low, high = max(k - _TRACK_HALF_WIDTH_BINS, 0), k + _TRACK_HALF_WIDTH_BINS + 1
                track = np.max(history[:, channel, low:high], axis=1)
                slope, r = growth_fit(track, frame_period_s=self._frame_period_s)
                rise = slope * (track.size - 1) * self._frame_period_s
                if rise >= settings.min_rise_db and r >= settings.min_correlation:
                    return Detection(
                        kind=DetectionKind.GROWING_PEAK,
                        channel=channel,
                        frequency_hz=peak_frequency_hz(latest, k, self._freqs_hz),
                        growth_db_per_s=slope,
                        level_dbfs=float(latest[k]),
                    )
        return None

    def _candidates(
        self, latest: NDArray[np.float64], band: NDArray[np.intp], floor_db: float
    ) -> list[int]:
        inner = band[(band > 0) & (band < latest.size - 1)]
        is_peak = (latest[inner] >= latest[inner - 1]) & (latest[inner] >= latest[inner + 1])
        prominent = inner[is_peak & (latest[inner] - floor_db >= self._settings.min_prominence_db)]
        order = np.argsort(latest[prominent])[::-1]
        return [int(k) for k in prominent[order][: self._settings.max_candidates]]

    def _trip(self, detection: Detection) -> None:
        self._detection = detection
        if detection.kind is DetectionKind.LEVEL_CEILING:
            reason = (
                f"feedback detector: channel {detection.channel} at "
                f"{detection.level_dbfs:.1f} dBFS, above the {self._settings.ceiling_dbfs:g} "
                "dBFS ceiling"
            )
        else:
            reason = (
                f"feedback detector: channel {detection.channel}, "
                f"{detection.frequency_hz:.0f} Hz growing at "
                f"{detection.growth_db_per_s:.1f} dB/s"
            )
        self._guard.trip(reason)
