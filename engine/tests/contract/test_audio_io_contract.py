"""Contract of the ``AudioIO`` port (ADR-0016), shared by every implementation.

Parametrised over the in-memory fake today; the simulator (task 2.4) and the DVS adapter
(task 2.5, marked hardware) join the list.
"""

import functools
from collections.abc import Callable

import numpy as np
import pytest

from clarivo.adapters.sim.virtual_room import (
    OctaveAbsorption,
    SurfaceAbsorption,
    VirtualRoomConfig,
)
from clarivo.bootstrap import SimulatedBench, build_simulated_bench
from clarivo.ports.audio import AudioIO, PlayRecordRequest
from clarivo.ports.cancellation import CancelToken, no_progress
from clarivo.ports.errors import OperationCancelledError
from port_fakes import FakeAudioIO
from room_fixtures import valid_room

FS_HZ = 48_000.0


@functools.cache
def _sim_bench() -> SimulatedBench:
    config = VirtualRoomConfig(
        fs_hz=FS_HZ,
        absorption=SurfaceAbsorption.uniform(OctaveAbsorption.uniform(0.3)),
        ir_length_s=0.1,
        n_rays=2000,
    )
    return build_simulated_bench(valid_room(), config, noise=None)


def _sim_audio(fs_hz: float) -> AudioIO:
    # Input 0 is the loopback: the stimulus itself, as the fake's loopback card records it.
    assert fs_hz == FS_HZ
    return _sim_bench().audio


IMPLEMENTATIONS: dict[str, Callable[..., AudioIO]] = {"fake": FakeAudioIO, "sim": _sim_audio}


class CountingSource:
    """A stimulus of ``n_blocks`` full blocks that counts how often it is asked."""

    def __init__(self, n_samples: int, *, silence_after_calls: int | None = None) -> None:
        self.calls = 0
        self._remaining = n_samples
        self._silence_after = silence_after_calls

    @property
    def finished(self) -> bool:
        return self._remaining <= 0

    def next_block(self, n_frames: int) -> np.ndarray:
        self.calls += 1
        if self._silence_after is not None and self.calls > self._silence_after:
            self._remaining = 0
            return np.zeros(n_frames)
        self._remaining -= n_frames
        return np.full(n_frames, 0.1)


@pytest.fixture(params=sorted(IMPLEMENTATIONS))
def audio(request: pytest.FixtureRequest) -> AudioIO:
    return IMPLEMENTATIONS[request.param](fs_hz=FS_HZ)


def _request() -> PlayRecordRequest:
    return PlayRecordRequest(output_channel=0, input_channels=(0,), fs_hz=FS_HZ, tail_s=0.0)


def test_the_source_is_asked_for_every_block(audio: AudioIO) -> None:
    # One next_block per callback is what makes the per-block E-STOP check work.
    source = CountingSource(10 * audio.block_frames)
    recording = audio.play_and_record(
        _request(), source, cancel=CancelToken(), progress=no_progress
    )
    assert source.calls * audio.block_frames == recording.samples.shape[0]


def test_silent_blocks_reach_the_output_as_silence(audio: AudioIO) -> None:
    source = CountingSource(10 * audio.block_frames, silence_after_calls=3)
    recording = audio.play_and_record(
        _request(), source, cancel=CancelToken(), progress=no_progress
    )
    assert not np.any(recording.samples[3 * audio.block_frames :])


def test_a_cancelled_run_raises(audio: AudioIO) -> None:
    token = CancelToken()
    token.cancel("operator")
    with pytest.raises(OperationCancelledError):
        audio.play_and_record(
            _request(), CountingSource(audio.block_frames), cancel=token, progress=no_progress
        )


def test_monitor_returns_when_cancelled(audio: AudioIO) -> None:
    token = CancelToken()
    token.cancel("operator")
    received: list[np.ndarray] = []
    audio.monitor((0,), received.append, cancel=token)
    assert received == []


def test_block_size_and_latency_are_reported(audio: AudioIO) -> None:
    assert audio.block_frames > 0
    assert audio.output_latency_s >= 0.0
    assert audio.fs_hz == FS_HZ
