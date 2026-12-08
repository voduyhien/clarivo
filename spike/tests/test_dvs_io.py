"""Tests for the real DVS device glue, with a fake ``sounddevice`` module (no PortAudio).

The fake stream calls the callback from a thread, block by block, like PortAudio. As in
sounddevice, an exception other than CallbackStop/CallbackAbort raised by the callback aborts
the stream and still calls ``finished_callback``.
"""

import sys
import threading
import types
from collections.abc import Callable, Iterator
from typing import Any

import numpy as np
import pytest

from bench import dvs_io
from bench.devices import RecordingError
from bench.dvs_io import DvsDevice
from bench.safe_player import LatencyBudgetError, SafeBlockSource
from clarivo.application import OutputPath, SafetyGuard

FS_HZ = 48_000.0
BLOCK = 256
N_FRAMES = 20 * BLOCK
# Pause between fake blocks: 20 blocks last 100 ms, ten E-STOP polls (10 ms each), so a test's
# poll sequence always runs before the stream ends.
BLOCK_PERIOD_S = 0.005


class CallbackStop(Exception):  # noqa: N818 - sounddevice's name
    pass


class CallbackAbort(Exception):  # noqa: N818 - sounddevice's name
    pass


class FakeStream:
    """Minimal ``sounddevice.Stream``: one thread, one callback per block."""

    instances: list["FakeStream"] = []  # noqa: RUF012 - test registry

    def __init__(
        self,
        *,
        channels: tuple[int, int],
        callback: Callable[..., None],
        finished_callback: Callable[[], None],
        **kwargs: Any,
    ) -> None:
        self.n_in, self.n_out = channels
        self.callback = callback
        self.finished = finished_callback
        self.latency = (0.005, FakeStream.output_latency_s)
        self.outputs: list[np.ndarray] = []
        self.started = False
        self.stopped = False
        self._thread: threading.Thread | None = None
        self._halt = threading.Event()
        FakeStream.instances.append(self)

    output_latency_s = 0.005
    status: Iterator[str] = iter(())
    stall = False
    bad_input = False

    def start(self) -> None:
        self.started = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        if FakeStream.stall:
            return  # never calls back and never finishes: a lost device
        try:
            while not self._halt.is_set():
                self._render(next(FakeStream.status, ""))
                self._halt.wait(BLOCK_PERIOD_S)
            # Once stopped, render one more block, as a real device plays out what it is given
            # after the stop: on a slow machine this thread may render no block between an
            # E-STOP and the stop, and the tests check the stream ends on silence.
            self._render("")
        except (CallbackStop, CallbackAbort):
            pass
        finally:
            self.finished()

    def _render(self, status: str) -> None:
        n_in = 2 if FakeStream.bad_input else self.n_in  # 2 does not broadcast to 4
        indata = np.tile(np.arange(n_in, dtype=np.float32), (BLOCK, 1))
        outdata = np.full((BLOCK, self.n_out), 9.0, dtype=np.float32)
        try:
            self.callback(indata, outdata, BLOCK, None, status)
        finally:
            self.outputs.append(outdata.copy())

    def stop(self) -> None:
        self.stopped = True
        self._halt.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def close(self) -> None:
        pass


@pytest.fixture(autouse=True)
def fake_sounddevice(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    module = types.ModuleType("sounddevice")
    module.CallbackStop = CallbackStop  # type: ignore[attr-defined]
    module.CallbackAbort = CallbackAbort  # type: ignore[attr-defined]
    module.Stream = FakeStream  # type: ignore[attr-defined]
    module.query_devices = lambda: [  # type: ignore[attr-defined]
        {"name": "Dante Virtual Soundcard", "max_input_channels": 64, "max_output_channels": 64}
    ]
    monkeypatch.setitem(sys.modules, "sounddevice", module)
    FakeStream.instances = []
    FakeStream.output_latency_s = 0.005
    FakeStream.status = iter(())
    FakeStream.stall = False
    FakeStream.bad_input = False
    return module


def _source(guard: SafetyGuard) -> SafeBlockSource:
    t = np.arange(N_FRAMES) / FS_HZ
    return SafeBlockSource(
        np.sin(2 * np.pi * 1_000.0 * t),
        guard=guard,
        path=OutputPath.ZONE_STIMULUS,
        level_dbfs=-20.0,
    )


def _device() -> DvsDevice:
    return DvsDevice(name="Dante", fs_hz=FS_HZ, block_frames=BLOCK, dante_latency_s=0.001)


def _play(
    source: SafeBlockSource, *, output: int = 1, poll: Callable[[], bool] = lambda: False
) -> np.ndarray:
    return _device().play_and_record(
        source, output=output, inputs=[3, 0], n_frames=N_FRAMES, route="Z1", poll_estop=poll
    )


def test_records_the_requested_inputs_in_order() -> None:
    guard = SafetyGuard()
    recording = _play(_source(guard))
    assert recording.shape == (N_FRAMES, 2)
    np.testing.assert_array_equal(recording[:, 0], 3.0)
    np.testing.assert_array_equal(recording[:, 1], 0.0)
    stream = FakeStream.instances[0]
    assert stream.stopped
    assert np.any(stream.outputs[0][:, 1] != 0.0)
    np.testing.assert_array_equal(stream.outputs[0][:, 0], 0.0)


def test_estop_key_silences_the_output_and_returns_without_error() -> None:
    guard = SafetyGuard()
    source = _source(guard)
    polls = iter([False, True])
    _play(source, poll=lambda: next(polls, False))
    assert source.stopped
    assert guard.trip_reason == "keyboard E-STOP"
    outputs = FakeStream.instances[0].outputs
    # Every block after the first silent one is silent too.
    first_silent = next(i for i, block in enumerate(outputs) if not np.any(block))
    for block in outputs[first_silent:]:
        np.testing.assert_array_equal(block, 0.0)


def test_error_in_the_callback_is_raised_and_trips() -> None:
    # The input block has the wrong shape: storing it fails after the output was filled, the
    # case sounddevice would only print to stderr.
    FakeStream.bad_input = True
    guard = SafetyGuard()
    with pytest.raises(RecordingError, match="callback") as info:
        _play(_source(guard))
    assert guard.is_tripped()
    assert isinstance(info.value.__cause__, ValueError)
    np.testing.assert_array_equal(FakeStream.instances[0].outputs[-1], 0.0)


def test_device_problem_is_raised() -> None:
    FakeStream.status = iter(["", "input overflow"])
    with pytest.raises(RecordingError, match="overflow"):
        _play(_source(SafetyGuard()))


def test_estop_is_not_hidden_by_a_device_problem() -> None:
    FakeStream.status = iter(["output underflow"])
    guard = SafetyGuard()
    source = _source(guard)
    _play(source, poll=lambda: True)
    assert source.stopped


def test_stalled_stream_trips_and_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dvs_io, "STREAM_TIMEOUT_MARGIN_S", 0.05)
    FakeStream.stall = True
    guard = SafetyGuard()
    with pytest.raises(RecordingError, match="stopped delivering"):
        _play(_source(guard))
    assert guard.trip_reason == "audio stream stalled"


def test_latency_budget_is_checked_before_start() -> None:
    FakeStream.output_latency_s = 0.040  # + 5.3 ms block + 10 ms poll + 1 ms Dante > 50 ms
    with pytest.raises(LatencyBudgetError):
        _play(_source(SafetyGuard()))
    assert not FakeStream.instances[0].started


def test_ctrl_c_trips_and_propagates() -> None:
    guard = SafetyGuard()

    def interrupt() -> bool:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _play(_source(guard), poll=interrupt)
    assert guard.trip_reason == "Ctrl+C"
    assert FakeStream.instances[0].stopped
