"""Audio I/O port: Dante Virtual Soundcard on the bench, simulators in tests (ADR-0016).

Blocking and cancellable. The adapter never receives a stimulus array: it pulls blocks from a
``StimulusSource``, and the application only hands it a source gated by the ``SafetyGuard``
(CLAUDE.md §6). The adapter asks for a block on **every** audio callback, so a tripped guard
silences the output within one block (ADR-0016: at most 50 ms with the output latency).

DVS channel numbers here are **0-based** indices of the sound card, not Tesira channels.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Protocol

import numpy as np
from numpy.typing import NDArray

from clarivo.domain.devices import LobeId
from clarivo.domain.room import Room
from clarivo.ports.cancellation import CancelToken, ProgressCallback
from clarivo.ports.checks import require_non_negative, require_positive
from clarivo.ports.errors import InvalidPortValueError

_RECORDING_NDIM = 2
# Default layout (decision S1 of task 2.4): loopback on input 0, the M23 on 1, lobes from 2.
_FIRST_LOBE_INPUT: Final = 2


def _require_channel_index(value: int, what: str) -> None:
    if value < 0:
        msg = f"{what} must be a 0-based index >= 0, got {value}"
        raise InvalidPortValueError(msg)


class StimulusSource(Protocol):
    """Hands out the stimulus block by block; silent once the E-STOP has tripped."""

    def next_block(self, n_frames: int) -> NDArray[np.float64]:
        """Return the next ``n_frames`` samples (zero after the end or after an E-STOP)."""
        ...

    @property
    def finished(self) -> bool:
        """True once the whole stimulus has been handed out, or the source was silenced."""
        ...


@dataclass(frozen=True, slots=True)
class PlayRecordRequest:
    """One synchronous play-and-record run.

    Attributes:
        output_channel: DVS output channel (0-based) that carries the stimulus.
        input_channels: DVS input channels (0-based) to record; distinct, at least one.
        fs_hz: Sample rate the device must run at.
        tail_s: Recording time after the stimulus ends (reverberation), >= 0.
    """

    output_channel: int
    input_channels: tuple[int, ...]
    fs_hz: float
    tail_s: float

    def __post_init__(self) -> None:
        _require_channel_index(self.output_channel, "output_channel")
        if not self.input_channels:
            msg = "at least one input channel must be recorded"
            raise InvalidPortValueError(msg)
        for channel in self.input_channels:
            _require_channel_index(channel, "input channel")
        if len(set(self.input_channels)) != len(self.input_channels):
            msg = "an input channel is listed twice"
            raise InvalidPortValueError(msg)
        require_positive(self.fs_hz, "fs_hz")
        require_non_negative(self.tail_s, "tail_s")


@dataclass(frozen=True, slots=True, eq=False)
class Recording:
    """Recorded input channels, sample-synchronous with the played stimulus.

    Attributes:
        samples: Shape ``(n_samples, n_channels)``, full scale 1.0; a read-only copy.
        fs_hz: Sample rate.
        input_channels: DVS input channel (0-based) of each column.
    """

    samples: NDArray[np.float64]
    fs_hz: float
    input_channels: tuple[int, ...]

    def __post_init__(self) -> None:
        if self.samples.ndim != _RECORDING_NDIM or not np.all(np.isfinite(self.samples)):
            msg = f"samples must be a finite 2-D array, got shape {self.samples.shape}"
            raise InvalidPortValueError(msg)
        if self.samples.shape[1] != len(self.input_channels):
            msg = (
                f"samples have {self.samples.shape[1]} channels, "
                f"input_channels lists {len(self.input_channels)}"
            )
            raise InvalidPortValueError(msg)
        require_positive(self.fs_hz, "fs_hz")
        copy = np.array(self.samples, dtype=np.float64)
        copy.setflags(write=False)
        object.__setattr__(self, "samples", copy)

    @property
    def duration_s(self) -> float:
        """Length of the recording in seconds."""
        return float(self.samples.shape[0]) / self.fs_hz


BlockCallback = Callable[[NDArray[np.float64]], None]
"""Receives each recorded block, shape ``(n_frames, n_channels)``; must return quickly."""


class AudioIO(Protocol):
    """Sample-synchronous playback and recording (DVS, or a simulator)."""

    @property
    def fs_hz(self) -> float:
        """Sample rate the device runs at."""
        ...

    @property
    def block_frames(self) -> int:
        """Frames per audio callback block; bounds the E-STOP silence time."""
        ...

    @property
    def output_latency_s(self) -> float:
        """Output latency reported by the device, s."""
        ...

    def play_and_record(
        self,
        request: PlayRecordRequest,
        source: StimulusSource,
        *,
        cancel: CancelToken,
        progress: ProgressCallback,
    ) -> Recording:
        """Play ``source`` on one channel and record the inputs until it ends plus the tail.

        Asks ``source`` for a block on every callback. Cancelling stops early: the output goes
        silent at once and the call raises.

        Raises:
            OperationCancelledError: If ``cancel`` was cancelled.
            DeviceConnectionError: If the device stopped delivering blocks.
        """
        ...

    def monitor(
        self, channels: tuple[int, ...], on_block: BlockCallback, *, cancel: CancelToken
    ) -> None:
        """Record ``channels`` and hand each block to ``on_block`` until cancelled.

        Plays nothing. Returns normally when ``cancel`` is cancelled.

        Raises:
            DeviceConnectionError: If the device stopped delivering blocks.
        """
        ...


@dataclass(frozen=True, slots=True)
class DvsLayout:
    """Which DVS channel (0-based) carries what (ADR-0002; default from decision S1 of 2.4).

    Attributes:
        lobe_inputs: DVS input of each lobe (the MXA920's Dante outputs, B17).
        stimulus_output: DVS output carrying the stimulus into Tesira.
        loopback_input: DVS input of ``CL_LoopbackRef``.
        mic_input: DVS input of the M23 (``CL_MeasIn``).
    """

    lobe_inputs: Mapping[LobeId, int]
    stimulus_output: int = 0
    loopback_input: int = 0
    mic_input: int = 1

    def __post_init__(self) -> None:
        _require_channel_index(self.stimulus_output, "stimulus_output")
        inputs = [self.loopback_input, self.mic_input, *self.lobe_inputs.values()]
        if min(inputs) < 0 or len(set(inputs)) != len(inputs):
            msg = f"every DVS input must be >= 0 and carry one signal, got {inputs}"
            raise InvalidPortValueError(msg)
        object.__setattr__(self, "lobe_inputs", MappingProxyType(dict(self.lobe_inputs)))

    @classmethod
    def default_for(cls, room: Room) -> DvsLayout:
        """Loopback on 0, M23 on 1, then the mapped lobes in channel-map order."""
        lobes = (entry.lobe_id for entry in room.channel_map.lobe_inputs)
        return cls({lobe: i for i, lobe in enumerate(lobes, start=_FIRST_LOBE_INPUT)})
