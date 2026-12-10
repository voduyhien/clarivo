"""FeedbackWatch: the detector runs on a worker thread fed from the audio monitor (task 2.3)."""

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
