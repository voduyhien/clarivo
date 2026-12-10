"""FeedbackWatch: the detector runs on a worker thread fed from the audio monitor (task 2.3)."""

import threading
import time
from collections.abc import Iterator

import numpy as np
import pytest
from loop_fixtures import FS_HZ, simulate_loop

from clarivo.application import SafetyGuard
from clarivo.application.errors import FeedbackMonitorOverrunError, InvalidDetectorInputError
from clarivo.application.feedback_detector import FeedbackDetector
from clarivo.application.feedback_watch import (
    MONITOR_QUEUE_S,
    FeedbackWatch,
    queue_capacity_blocks,
)
from clarivo.ports.cancellation import CancelToken
from clarivo.ports.errors import DeviceConnectionError
from port_fakes import FakeAudioIO

# The fake hands out blocks as fast as it can (not in real time), so the functional tests use a
# queue longer than the whole signal; the overrun test uses a short one.
UNBOUNDED_BLOCKS = 100_000


def _watch(guard: SafetyGuard, *, capacity: int = UNBOUNDED_BLOCKS) -> FeedbackWatch:
    detector = FeedbackDetector(guard, fs_hz=FS_HZ, n_channels=1)
    return FeedbackWatch(guard, detector, capacity_blocks=capacity)


def test_a_howl_trips_the_guard_and_is_returned() -> None:
    guard = SafetyGuard()
    # Baseline 3 s at -10 dB, then 6 s at +3 dB above the loop threshold: a growing howl.
    audio = FakeAudioIO(fs_hz=FS_HZ, monitor_blocks=simulate_loop([(3.0, -10.0), (6.0, 3.0)]))
    detection = _watch(guard).run(audio, (0,), cancel=CancelToken())
    assert detection is not None
    assert guard.is_tripped()


def test_a_stable_loop_does_not_trip() -> None:
    guard = SafetyGuard()
    audio = FakeAudioIO(fs_hz=FS_HZ, monitor_blocks=simulate_loop([(5.0, -10.0)]))
    assert _watch(guard).run(audio, (0,), cancel=CancelToken()) is None
    assert not guard.is_tripped()


def test_a_detector_that_falls_behind_trips_the_guard() -> None:
    guard = SafetyGuard()

    class SlowDetector(FeedbackDetector):
        def feed(self, block: np.ndarray):  # type: ignore[no-untyped-def]
            time.sleep(0.01)
            return super().feed(block)

    detector = SlowDetector(guard, fs_hz=FS_HZ, n_channels=1)
    watch = FeedbackWatch(guard, detector, capacity_blocks=2)
    audio = FakeAudioIO(fs_hz=FS_HZ, monitor_blocks=simulate_loop([(2.0, -10.0)]))
    with pytest.raises(FeedbackMonitorOverrunError):
        watch.run(audio, (0,), cancel=CancelToken())
    assert guard.is_tripped()
    assert "behind" in (guard.trip_reason or "")


def test_a_detector_error_trips_the_guard_and_is_raised() -> None:
    guard = SafetyGuard()
    blocks = [np.zeros((512, 2))]  # two channels into a one-channel detector
    audio = FakeAudioIO(fs_hz=FS_HZ, monitor_blocks=blocks)
    with pytest.raises(InvalidDetectorInputError):
        _watch(guard).run(audio, (0, 1), cancel=CancelToken())
    assert guard.is_tripped()


def test_a_lost_device_trips_the_guard() -> None:
    guard = SafetyGuard()

    class LostAudio(FakeAudioIO):
        def monitor(self, *args: object, **kwargs: object) -> None:
            msg = "sound card gone"
            raise DeviceConnectionError(msg)

    with pytest.raises(DeviceConnectionError):
        _watch(guard).run(LostAudio(fs_hz=FS_HZ), (0,), cancel=CancelToken())
    assert guard.is_tripped()


def test_cancel_stops_monitoring_without_a_trip() -> None:
    guard, token = SafetyGuard(), CancelToken()
    token.cancel("operator")
    audio = FakeAudioIO(fs_hz=FS_HZ, monitor_blocks=simulate_loop([(5.0, -10.0)]))
    assert _watch(guard).run(audio, (0,), cancel=token) is None
    assert not guard.is_tripped()


def test_queue_holds_half_a_second() -> None:
    assert MONITOR_QUEUE_S == 0.5
    # 0.5 s at 48 kHz in 256-frame blocks = 93.75, rounded up.
    assert queue_capacity_blocks(fs_hz=48_000.0, block_frames=256) == 94


def test_a_cancel_during_monitoring_stops_it_without_a_trip() -> None:
    guard, token = SafetyGuard(), CancelToken()
    blocks = list(simulate_loop([(1.0, -10.0)]))

    def cancelling_blocks() -> Iterator[np.ndarray]:
        for index, block in enumerate(blocks):
            if index == 10:
                token.cancel("operator")
            yield block

    audio = FakeAudioIO(fs_hz=FS_HZ, monitor_blocks=cancelling_blocks())
    assert _watch(guard).run(audio, (0,), cancel=token) is None
    assert not guard.is_tripped()


def test_blocks_after_a_detector_error_are_drained() -> None:
    guard = SafetyGuard()
    blocks = [np.zeros((512, 2)), np.zeros((512, 2)), np.zeros((512, 2))]
    audio = FakeAudioIO(fs_hz=FS_HZ, monitor_blocks=blocks)
    with pytest.raises(InvalidDetectorInputError):
        _watch(guard).run(audio, (0, 1), cancel=CancelToken())


@pytest.mark.parametrize("capacity", [0, -1])
def test_a_capacity_that_would_unbound_the_queue_is_refused(capacity: int) -> None:
    # Review B5: queue.Queue(maxsize <= 0) is unbounded and would hide an overrun.
    with pytest.raises(InvalidDetectorInputError, match="capacity"):
        _watch(SafetyGuard(), capacity=capacity)


@pytest.mark.parametrize(
    ("fs_hz", "block_frames"), [(48_000.0, 0), (48_000.0, -256), (0.0, 256), (-1.0, 256)]
)
def test_queue_capacity_inputs_are_checked(fs_hz: float, block_frames: int) -> None:
    with pytest.raises(InvalidDetectorInputError):
        queue_capacity_blocks(fs_hz=fs_hz, block_frames=block_frames)


def test_an_overrun_trips_only_once() -> None:
    trips: list[str] = []

    class CountingGuard(SafetyGuard):
        def trip(self, reason: str) -> None:
            trips.append(reason)
            super().trip(reason)

    guard = CountingGuard()

    class SlowDetector(FeedbackDetector):
        def feed(self, block: np.ndarray):  # type: ignore[no-untyped-def]
            time.sleep(0.01)
            return super().feed(block)

    watch = FeedbackWatch(guard, SlowDetector(guard, fs_hz=FS_HZ, n_channels=1), capacity_blocks=2)
    audio = FakeAudioIO(fs_hz=FS_HZ, monitor_blocks=simulate_loop([(2.0, -10.0)]))
    with pytest.raises(FeedbackMonitorOverrunError):
        watch.run(audio, (0,), cancel=CancelToken())
    assert trips == ["feedback monitor fell behind the audio"]


class _StuckDetector(FeedbackDetector):
    """Blocks inside feed until released, like a worker that hangs."""

    release = threading.Event()
    entered = threading.Event()

    def feed(self, block: np.ndarray):  # type: ignore[no-untyped-def]
        _StuckDetector.entered.set()
        _StuckDetector.release.wait()


class _DeafAudio(FakeAudioIO):
    """Keeps delivering blocks after the watch asked it to stop, as a slow adapter may."""

    def monitor(self, channels, on_block, *, cancel):  # type: ignore[no-untyped-def]
        on_block(self._blocks[0])
        # Deterministic: the worker is inside feed (stuck) before the next blocks arrive.
        _StuckDetector.entered.wait(5.0)
        for block in self._blocks[1:]:
            on_block(block)

    def __init__(self, blocks: list[np.ndarray]) -> None:
        super().__init__(fs_hz=FS_HZ)
        self._blocks = blocks


def test_a_stuck_worker_ends_monitoring_with_a_trip() -> None:
    guard = SafetyGuard()
    _StuckDetector.release.clear()
    _StuckDetector.entered.clear()
    watch = FeedbackWatch(
        guard,
        _StuckDetector(guard, fs_hz=FS_HZ, n_channels=1),
        capacity_blocks=1,
        stop_timeout_s=0.05,
    )
    blocks = [np.zeros((512, 1)) for _ in range(5)]
    try:
        with pytest.raises(FeedbackMonitorOverrunError, match="stopped taking blocks"):
            watch.run(_DeafAudio(blocks), (0,), cancel=CancelToken())
        assert guard.is_tripped()
    finally:
        _StuckDetector.release.set()


def test_a_worker_that_does_not_end_is_reported() -> None:
    guard = SafetyGuard()
    _StuckDetector.release.clear()
    _StuckDetector.entered.clear()
    watch = FeedbackWatch(
        guard,
        _StuckDetector(guard, fs_hz=FS_HZ, n_channels=1),
        capacity_blocks=10,
        stop_timeout_s=0.05,
    )
    try:
        with pytest.raises(FeedbackMonitorOverrunError, match="did not stop"):
            watch.run(_DeafAudio([np.zeros((512, 1))]), (0,), cancel=CancelToken())
        assert guard.is_tripped()
    finally:
        _StuckDetector.release.set()
