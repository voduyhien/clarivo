"""What a measurement needs from an audio device: play one channel and record several, in sync."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from bench.safe_player import SafeBlockSource


class RecordingError(RuntimeError):
    """The recording is not usable (dropped samples, device error)."""


class EmergencyStoppedError(RuntimeError):
    """The E-STOP stopped the stimulus; the measurement is void."""


class DuplexDevice(Protocol):
    """A full-duplex device whose output and inputs share one sample clock."""

    def play_and_record(
        self,
        source: SafeBlockSource,
        *,
        output: int,
        inputs: Sequence[int],
        n_frames: int,
        route: str,
        poll_estop: Callable[[], bool],
    ) -> NDArray[np.float64]:
        """Play ``source`` on ``output`` while recording ``inputs``.

        Args:
            source: E-STOP-gated stimulus.
            output: Zero-based output channel.
            inputs: Zero-based input channels, in the order of the returned columns.
            n_frames: Frames to record.
            route: What the operator has routed by hand (a zone name, or ``g_test``); the
                simulator uses it to choose the acoustic path, a real device ignores it.
            poll_estop: Called between blocks; returning True trips the E-STOP.

        Returns:
            Recording, shape ``(n_frames, len(inputs))``. If the E-STOP tripped, the source is
            stopped and the caller discards the recording.
        """
        ...
