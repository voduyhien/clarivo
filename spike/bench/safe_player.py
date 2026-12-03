"""Stimulus source that checks the E-STOP on every audio block (CLAUDE.md §6, ADR-0016).

The audio callback asks this source for each output block. Before producing a block the source
checks ``SafetyGuard.is_tripped()``; once tripped it outputs silence for good, even after a reset,
so a stopped measurement can never resume by itself. The level is authorised by the guard when the
source is created, and the stimulus is scaled to exactly that peak level. No ramp is applied at
the start: the sweep's own fade-in does that (decision 1.0-Q3).

This module does not import ``sounddevice``, so it is tested without audio hardware.
"""

from __future__ import annotations

import math
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.application import OutputPath, SafetyGuard

# ADR-0016: after an E-STOP the stimulus must be silent within 50 ms. The worst case is one block
# already handed to the device plus the device's output latency.
ESTOP_AUDIO_BUDGET_S: Final = 0.050
_MS_PER_S: Final = 1e3


class LatencyBudgetError(ValueError):
    """The audio block plus output latency would exceed the E-STOP budget."""


class SafeBlockSource:
    """Hands out a stimulus block by block, silent once the E-STOP has tripped."""

    def __init__(
        self,
        stimulus: NDArray[np.float64],
        *,
        guard: SafetyGuard,
        path: OutputPath,
        level_dbfs: float,
    ) -> None:
        """Authorise the level and scale the stimulus to it.

        Args:
            stimulus: Mono stimulus, any peak; it is rescaled.
            guard: The session's safety guard.
            path: Output path the stimulus is played on.
            level_dbfs: Peak level to play at.

        Raises:
            EmergencyStopActiveError: If the guard is tripped.
            LevelAboveCeilingError: If the level is above the path's ceiling.
            InvalidLevelError: If the level is not valid.
            ValueError: If the stimulus is silent, not 1-D or not finite.
        """
        guard.authorise_level(path, level_dbfs)
        if stimulus.ndim != 1 or not np.all(np.isfinite(stimulus)):
            msg = "stimulus must be a finite 1-D array"
            raise ValueError(msg)
        peak = float(np.max(np.abs(stimulus))) if stimulus.size else 0.0
        if peak == 0.0:
            msg = "stimulus is silent"
            raise ValueError(msg)
        self._signal: NDArray[np.float64] = stimulus * (10.0 ** (level_dbfs / 20.0) / peak)
        self._guard = guard
        self._position = 0
        self._stopped = False

    @property
    def signal(self) -> NDArray[np.float64]:
        """The whole stimulus at its authorised level, as played (read-only view)."""
        view = self._signal.view()
        view.setflags(write=False)
        return view

    @property
    def stopped(self) -> bool:
        """True once an E-STOP or an error has silenced the source for good."""
        return self._stopped

    @property
    def finished(self) -> bool:
        """True once the whole stimulus has been handed out."""
        return self._position >= self._signal.size

    def next_block(self, n_frames: int) -> NDArray[np.float64]:
        """Return the next ``n_frames`` samples, or silence if the E-STOP has tripped.

        Args:
            n_frames: Block length.

        Returns:
            The block, zero-padded after the end of the stimulus.
        """
        block = np.zeros(n_frames)
        if self._stopped or self._guard.is_tripped():
            self._stopped = True
            return block
        chunk = self._signal[self._position : self._position + n_frames]
        block[: chunk.size] = chunk
        self._position += n_frames
        return block

    def trip(self, reason: str) -> None:
        """Trip the E-STOP (e.g. a key press seen by the device loop) and silence the source."""
        self._stopped = True
        self._guard.trip(reason)

    def fill(self, out: NDArray[np.float64], *, channel: int) -> None:
        """Fill an output buffer: the stimulus on one channel, silence on the others.

        Any error trips the E-STOP and leaves the buffer silent before it propagates, so the
        audio callback can never play stale samples.

        Args:
            out: Output buffer of the audio callback, shape ``(n_frames, n_channels)``.
            channel: Zero-based output channel that carries the stimulus.
        """
        try:
            out.fill(0.0)
            out[:, channel] = self.next_block(out.shape[0])
        except Exception:
            self.trip("error while filling the audio output")
            out.fill(0.0)
            raise


def check_latency_budget(
    *, block_frames: int, fs_hz: float, output_latency_s: float, extra_latency_s: float = 0.0
) -> None:
    """Refuse a stream whose E-STOP silence time would exceed ADR-0016's 50 ms.

    The budget runs from the key press to silence at the loudspeaker: the poll interval that
    notices the key and the Dante/Tesira latency after the computer are passed as
    ``extra_latency_s``; one block already handed to the device plus its output latency follow.

    Args:
        block_frames: Frames per audio callback block.
        fs_hz: Sample rate.
        output_latency_s: Output latency reported by the audio device.
        extra_latency_s: Other latency on the way (key polling, Dante receive), >= 0.

    Raises:
        LatencyBudgetError: If the total exceeds the budget.
        ValueError: If a value is not valid.
    """
    if block_frames <= 0 or not (math.isfinite(fs_hz) and fs_hz > 0.0):
        msg = f"need block_frames > 0 and fs_hz > 0, got {block_frames!r}, {fs_hz!r}"
        raise ValueError(msg)
    for name, value in (
        ("output_latency_s", output_latency_s),
        ("extra_latency_s", extra_latency_s),
    ):
        if not (math.isfinite(value) and value >= 0.0):
            msg = f"{name} must be finite and >= 0, got {value!r}"
            raise ValueError(msg)
    total_s = block_frames / fs_hz + output_latency_s + extra_latency_s
    if total_s > ESTOP_AUDIO_BUDGET_S:
        msg = (
            f"block {block_frames / fs_hz * _MS_PER_S:.1f} ms + output latency "
            f"{output_latency_s * _MS_PER_S:.1f} ms + other {extra_latency_s * _MS_PER_S:.1f} ms = "
            f"{total_s * _MS_PER_S:.1f} ms exceeds the E-STOP budget of "
            f"{ESTOP_AUDIO_BUDGET_S * _MS_PER_S:.0f} ms (ADR-0016); use a smaller block"
        )
        raise LatencyBudgetError(msg)
