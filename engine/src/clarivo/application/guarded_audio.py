"""Guarded playback: the only way a use case plays a stimulus (CLAUDE.md §6, ADR-0016).

Rewritten from the bench-proven ``spike/bench/safe_player.py`` (Phase 1). The stimulus reaches
the audio adapter only as a ``GuardedStimulus``: the level is authorised when it is created, and
every block checks ``SafetyGuard.is_tripped()``; once tripped the source is silent for good, even
after a reset, so a stopped measurement never resumes by itself. ``play_guarded`` also refuses a
device whose block plus output latency would break the 50 ms budget, tracks the applied level,
and trips the guard if the device is lost mid-run.
"""

from __future__ import annotations

import logging
import math
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.application.errors import (
    EmergencyStopActiveError,
    InvalidStimulusError,
    LatencyBudgetError,
)
from clarivo.application.safety import SILENCE_FLOOR_DBFS, OutputPath, SafetyGuard
from clarivo.ports.audio import AudioIO, PlayRecordRequest, Recording
from clarivo.ports.cancellation import CancelToken, ProgressCallback
from clarivo.ports.errors import DeviceConnectionError

_LOGGER = logging.getLogger(__name__)

# ADR-0016: after an E-STOP the stimulus must be silent within 50 ms. The worst case is the
# block already handed to the device plus the device's output latency.
ESTOP_AUDIO_BUDGET_S: Final = 0.050
_MS_PER_S: Final = 1e3
# Amplitude ratio to dB: 20·log10.
_AMPLITUDE_DB_FACTOR: Final = 20.0


class GuardedStimulus:
    """A ``StimulusSource`` that is silent once the E-STOP has tripped."""

    def __init__(
        self,
        stimulus: NDArray[np.float64],
        *,
        guard: SafetyGuard,
        path: OutputPath,
        level_dbfs: float,
    ) -> None:
        """Authorise the level and scale the stimulus to exactly that peak.

        No ramp at the start: the stimulus's own fade-in does that (decision 1.0-Q3).

        Args:
            stimulus: Mono stimulus, any peak; it is rescaled.
            guard: The session's safety guard.
            path: Output path the stimulus is played on.
            level_dbfs: Peak level to play at.

        Raises:
            EmergencyStopActiveError: If the guard is tripped.
            LevelAboveCeilingError, InvalidLevelError: If the level is refused.
            InvalidStimulusError: If the stimulus is silent, not 1-D or not finite.
        """
        guard.authorise_level(path, level_dbfs)
        if stimulus.ndim != 1 or stimulus.size == 0 or not np.all(np.isfinite(stimulus)):
            msg = "stimulus must be a finite, non-empty 1-D array"
            raise InvalidStimulusError(msg)
        peak = float(np.max(np.abs(stimulus)))
        if peak == 0.0:
            msg = "stimulus is silent"
            raise InvalidStimulusError(msg)
        self._signal: NDArray[np.float64] = stimulus * (
            10.0 ** (level_dbfs / _AMPLITUDE_DB_FACTOR) / peak
        )
        self._guard = guard
        self._position = 0
        self._stopped = False

    @property
    def stopped(self) -> bool:
        """True once an E-STOP or an error has silenced the source for good."""
        return self._stopped

    @property
    def finished(self) -> bool:
        """True once the whole stimulus has been handed out, or the source is stopped."""
        return self._stopped or self._position >= self._signal.size

    def next_block(self, n_frames: int) -> NDArray[np.float64]:
        """Return the next ``n_frames`` samples, or silence once the E-STOP has tripped.

        Any error trips the E-STOP before it propagates, so the device never plays stale
        samples.

        Raises:
            InvalidStimulusError: If ``n_frames`` is not positive.
        """
        try:
            if n_frames <= 0:
                msg = f"n_frames must be > 0, got {n_frames}"
                raise InvalidStimulusError(msg)
            block = np.zeros(n_frames)
            if self._stopped or self._guard.is_tripped():
                self._stopped = True
                return block
            chunk = self._signal[self._position : self._position + n_frames]
            block[: chunk.size] = chunk
            self._position += n_frames
        except Exception:
            self._stopped = True
            self._guard.trip("error while producing an audio block")
            raise
        return block


def check_latency_budget(
    *, block_frames: int, fs_hz: float, output_latency_s: float, extra_latency_s: float = 0.0
) -> None:
    """Refuse a device whose E-STOP silence time would exceed ``ESTOP_AUDIO_BUDGET_S``.

    The silence time is one block already handed to the device, its output latency, and any
    other latency on the way (Dante receive, how fast the E-STOP press is noticed).

    Raises:
        LatencyBudgetError: If a value is invalid or the total exceeds the budget.
    """
    if block_frames <= 0 or not (math.isfinite(fs_hz) and fs_hz > 0.0):
        msg = f"need block_frames > 0 and fs_hz > 0, got {block_frames!r}, {fs_hz!r}"
        raise LatencyBudgetError(msg)
    for name, value in (
        ("output_latency_s", output_latency_s),
        ("extra_latency_s", extra_latency_s),
    ):
        if not (math.isfinite(value) and value >= 0.0):
            msg = f"{name} must be finite and >= 0, got {value!r}"
            raise LatencyBudgetError(msg)
    total_s = block_frames / fs_hz + output_latency_s + extra_latency_s
    if total_s > ESTOP_AUDIO_BUDGET_S:
        msg = (
            f"E-STOP silence time {total_s * _MS_PER_S:.1f} ms exceeds "
            f"{ESTOP_AUDIO_BUDGET_S * _MS_PER_S:.0f} ms: use a smaller audio block"
        )
        raise LatencyBudgetError(msg)


def play_guarded(
    audio: AudioIO,
    guard: SafetyGuard,
    *,
    stimulus: NDArray[np.float64],
    path: OutputPath,
    level_dbfs: float,
    request: PlayRecordRequest,
    cancel: CancelToken,
    progress: ProgressCallback,
    extra_latency_s: float,
) -> Recording:
    """Play a stimulus through the guard and record the inputs.

    Args:
        audio: The sound card.
        guard: The session's safety guard.
        stimulus: Mono stimulus; scaled to ``level_dbfs`` peak.
        path: Output path, for the level ceiling.
        level_dbfs: Peak level, dBFS.
        request: Channels and tail; its sample rate must be the device's.
        cancel: Stops the run.
        progress: Progress callback.
        extra_latency_s: Latency after the computer, counted in the E-STOP budget: Dante
            receive plus Tesira processing (measured in Phase 1), plus how fast the E-STOP press
            is noticed. Required, so that the budget is never checked on the computer alone.

    Returns:
        The recording.

    Raises:
        InvalidStimulusError: If the stimulus or the sample rate does not fit.
        LatencyBudgetError: If the device cannot meet the 50 ms budget; nothing is played.
        EmergencyStopActiveError: If the guard is tripped before or during the run.
        LevelAboveCeilingError, InvalidLevelError: If the level is refused.
        OperationCancelledError: If cancelled.
        DeviceConnectionError: If the device is lost; the guard is tripped first.
    """
    if request.fs_hz != audio.fs_hz:
        msg = (
            f"request sample rate {request.fs_hz:g} Hz differs from the device's {audio.fs_hz:g} Hz"
        )
        raise InvalidStimulusError(msg)
    check_latency_budget(
        block_frames=audio.block_frames,
        fs_hz=audio.fs_hz,
        output_latency_s=audio.output_latency_s,
        extra_latency_s=extra_latency_s,
    )
    source = GuardedStimulus(stimulus, guard=guard, path=path, level_dbfs=level_dbfs)
    guard.record_applied(path, level_dbfs)
    try:
        recording = audio.play_and_record(request, source, cancel=cancel, progress=progress)
    except DeviceConnectionError:
        guard.trip("audio device lost during playback")
        raise
    finally:
        guard.record_applied(path, SILENCE_FLOOR_DBFS)
    if source.stopped:
        msg = f"playback stopped by the E-STOP ({guard.trip_reason}); the recording is incomplete"
        _LOGGER.warning(msg)
        raise EmergencyStopActiveError(msg)
    return recording
