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
            Recording, shape ``(n_frames, len(inputs))``. After an E-STOP this returns normally
            with a partial recording; the caller checks ``source.stopped``, discards the recording
            and raises ``EmergencyStoppedError``. Memory: 64 inputs x 8 s x 48 kHz in float64 is
            about 200 MB, fine on a laptop.

        Raises:
            RecordingError: If the recording is unusable for a reason other than the E-STOP.
        """
        ...
