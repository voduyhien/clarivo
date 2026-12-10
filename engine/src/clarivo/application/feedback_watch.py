"""Runs the feedback detector on the recorded blocks, off the audio thread (ADR-0016).

The audio adapter calls ``on_block`` from its callback; that only copies the block into a
bounded queue. A worker thread feeds the queue to ``FeedbackDetector``, which trips the guard on
feedback. This follows the detector's own advice: its FFTs hold the GIL for milliseconds and
must not run inside a PortAudio callback (``feedback_detector`` module docstring).

If the queue is full the detector has fallen behind and the loop is no longer watched: the
guard is tripped (decision P4 of task 2.3). A detector error or a lost device trips it too.
"""

from __future__ import annotations

import logging
import math
import queue
import threading
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.application.errors import FeedbackMonitorOverrunError, InvalidDetectorInputError
from clarivo.application.feedback_detector import Detection, FeedbackDetector
from clarivo.application.safety import SafetyGuard
from clarivo.ports.audio import AudioIO
from clarivo.ports.cancellation import CancelToken
from clarivo.ports.errors import DeviceConnectionError

_LOGGER = logging.getLogger(__name__)

# Decision P4 of task 2.3 (proposal): the queue holds 0.5 s of audio. The detector needs about
# 1 ms per 1024-sample block at 8 channels (feedback_detector), far below real time.
MONITOR_QUEUE_S: Final = 0.5
# How long the end of monitoring waits for the worker to take the end marker and stop. The
# worker only drains a queue of at most MONITOR_QUEUE_S of audio, far faster than real time.
WORKER_STOP_TIMEOUT_S: Final = 5.0


def queue_capacity_blocks(*, fs_hz: float, block_frames: int) -> int:
    """Number of blocks that hold ``MONITOR_QUEUE_S`` of audio, rounded up.

    Raises:
        InvalidDetectorInputError: If the sample rate or block size is not positive.
    """
    if not (math.isfinite(fs_hz) and fs_hz > 0.0) or block_frames <= 0:
        msg = f"need fs_hz > 0 and block_frames > 0, got {fs_hz!r}, {block_frames!r}"
        raise InvalidDetectorInputError(msg)
    return math.ceil(MONITOR_QUEUE_S * fs_hz / block_frames)


class FeedbackWatch:
    """Feeds monitored blocks to a feedback detector on a worker thread."""

    def __init__(
        self,
        guard: SafetyGuard,
        detector: FeedbackDetector,
        *,
        capacity_blocks: int,
        stop_timeout_s: float = WORKER_STOP_TIMEOUT_S,
    ) -> None:
        """Create a watch.

        Args:
            guard: The session's safety guard (the detector trips the same one).
            detector: A fresh detector for the monitored channels.
            capacity_blocks: Queue length, >= 1; see ``queue_capacity_blocks``.
            stop_timeout_s: How long the end of monitoring waits for the worker.

        Raises:
            InvalidDetectorInputError: If ``capacity_blocks`` is below 1.
        """
        if capacity_blocks < 1:
            # queue.Queue treats a size <= 0 as unbounded, which would hide an overrun (P4).
            msg = f"queue capacity must be >= 1 block, got {capacity_blocks}"
            raise InvalidDetectorInputError(msg)
        self._guard = guard
        self._detector = detector
        self._capacity = capacity_blocks
        self._stop_timeout_s = stop_timeout_s

    def run(
        self, audio: AudioIO, channels: tuple[int, ...], *, cancel: CancelToken
    ) -> Detection | None:
        """Monitor ``channels`` until cancelled, feedback is found or the device stops.

        Returns:
            The detection that tripped the guard, or None.

        Raises:
            FeedbackMonitorOverrunError: If the detector fell behind (the guard is tripped).
            DeviceConnectionError: If the device was lost (the guard is tripped).
            InvalidDetectorInputError: If the blocks do not fit the detector (guard tripped).
        """
        blocks: queue.Queue[NDArray[np.float64] | None] = queue.Queue(maxsize=self._capacity)
        stop = CancelToken()
        errors: list[Exception] = []
        overrun = threading.Event()

        def worker() -> None:
            # Takes every block up to the end marker, also after an error, so the producer's
            # put(None) below can never block on a full queue.
            while (block := blocks.get()) is not None:
                if errors:
                    continue
                try:
                    if self._detector.feed(block) is not None:
                        stop.cancel("feedback detected")
                except Exception as error:  # noqa: BLE001 - stored, the guard tripped, re-raised
                    errors.append(error)
                    stop.cancel("feedback detector failed")
                    self._guard.trip(f"feedback detector failed: {error}")

        def on_block(block: NDArray[np.float64]) -> None:
            if cancel.is_cancelled:
                stop.cancel(cancel.reason or "cancelled")
                return
            if overrun.is_set():
                return
            try:
                blocks.put_nowait(np.array(block, dtype=np.float64))
            except queue.Full:
                overrun.set()
                stop.cancel("feedback monitor fell behind")
                self._guard.trip("feedback monitor fell behind the audio")

        if cancel.is_cancelled:
            return None
        thread = threading.Thread(target=worker, name="clarivo-feedback", daemon=True)
        thread.start()
        try:
            audio.monitor(channels, on_block, cancel=stop)
        except DeviceConnectionError:
            self._guard.trip("audio device lost while monitoring feedback")
            raise
        finally:
            self._stop_worker(blocks, thread)
        if errors:
            raise errors[0]
        if overrun.is_set():
            msg = f"the feedback detector fell behind ({self._capacity} blocks queued)"
            raise FeedbackMonitorOverrunError(msg)
        return self._detector.detection

    def _stop_worker(
        self, blocks: queue.Queue[NDArray[np.float64] | None], thread: threading.Thread
    ) -> None:
        try:
            blocks.put(None, timeout=self._stop_timeout_s)
        except queue.Full as error:
            self._guard.trip("feedback worker stopped taking blocks")
            msg = "the feedback worker stopped taking blocks"
            raise FeedbackMonitorOverrunError(msg) from error
        thread.join(self._stop_timeout_s)
        if thread.is_alive():
            self._guard.trip("feedback worker did not stop")
            msg = "the feedback worker did not stop"
            raise FeedbackMonitorOverrunError(msg)
