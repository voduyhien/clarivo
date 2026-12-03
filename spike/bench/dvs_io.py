"""Dante Virtual Soundcard through ``sounddevice``: one full-duplex stream per measurement.

``sounddevice`` is imported inside ``play_and_record`` only (CLAUDE.md §2), so the rest of the
bench code and its tests run on machines without PortAudio. Output and input share one stream,
so they are sample-synchronous. The callback asks the E-STOP-gated source for every block; the
main thread polls the keyboard E-STOP while the stream runs.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from bench.devices import RecordingError
from bench.safe_player import SafeBlockSource, check_latency_budget

_LOGGER = logging.getLogger(__name__)

# How often the main thread polls the keyboard E-STOP while a stream runs. The audio side of the
# 50 ms budget is bounded by the per-block check in the callback (check_latency_budget); this
# only bounds how fast a key press is noticed.
ESTOP_POLL_INTERVAL_S: Final = 0.01
# After an E-STOP, let two more (silent) blocks play so the device buffer flushes silence.
_FLUSH_BLOCKS: Final = 2


class DeviceNotFoundError(LookupError):
    """No audio device matches the configured name and channel counts."""


def select_device(
    devices: Sequence[Mapping[str, Any]], name: str, *, n_inputs: int, n_outputs: int
) -> int:
    """Return the index of the first device whose name contains ``name`` and has enough channels.

    Args:
        devices: Device descriptions as returned by ``sounddevice.query_devices()``.
        name: Case-insensitive substring of the device name.
        n_inputs: Input channels needed.
        n_outputs: Output channels needed.

    Returns:
        Index of the device.

    Raises:
        DeviceNotFoundError: If no device matches.
    """
    matches = [i for i, d in enumerate(devices) if name.lower() in str(d["name"]).lower()]
    for index in matches:
        device = devices[index]
        if (
            int(device["max_input_channels"]) >= n_inputs
            and int(device["max_output_channels"]) >= n_outputs
        ):
            return index
    if matches:
        msg = f"device {name!r} has fewer than {n_inputs} inputs or {n_outputs} outputs"
    else:
        names = ", ".join(str(d["name"]) for d in devices)
        msg = f"no audio device named like {name!r}; found: {names}"
    raise DeviceNotFoundError(msg)


class DvsDevice:
    """Real ``DuplexDevice`` on Dante Virtual Soundcard (or any PortAudio device)."""

    def __init__(self, *, name: str, fs_hz: float, block_frames: int) -> None:
        """Remember the device settings; nothing is opened until a measurement.

        Args:
            name: Substring of the device name.
            fs_hz: Sample rate; must match the Dante network.
            block_frames: Frames per callback block.
        """
        self._name = name
        self._fs_hz = fs_hz
        self._block_frames = block_frames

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
        """Play and record on the DVS; see ``DuplexDevice.play_and_record``.

        Raises:
            DeviceNotFoundError: If the device is not found.
            LatencyBudgetError: If block plus output latency exceeds the E-STOP budget.
            RecordingError: If the device reported dropped samples.
        """
        import sounddevice as sd  # noqa: PLC0415 - lazy: PortAudio only where audio is used

        del route  # routing is done by hand on Tesira
        n_in = max(inputs) + 1
        n_out = output + 1
        index = select_device(sd.query_devices(), self._name, n_inputs=n_in, n_outputs=n_out)
        recorded = np.zeros((n_frames, n_in))
        position = [0]
        problems: list[str] = []
        done = threading.Event()

        def callback(indata: Any, outdata: Any, frames: int, time: Any, status: Any) -> None:  # noqa: ANN401 - sounddevice types
            del time
            if status:
                problems.append(str(status))
            source.fill(outdata, channel=output)
            start = position[0]
            take = min(frames, n_frames - start)
            recorded[start : start + take] = indata[:take]
            position[0] = start + take
            if position[0] >= n_frames:
                raise sd.CallbackStop

        stream = sd.Stream(
            device=(index, index),
            samplerate=self._fs_hz,
            blocksize=self._block_frames,
            channels=(n_in, n_out),
            dtype="float32",
            latency="low",
            callback=callback,
            finished_callback=done.set,
        )
        try:
            check_latency_budget(
                block_frames=self._block_frames,
                fs_hz=self._fs_hz,
                output_latency_s=float(stream.latency[1]),
            )
            stream.start()
            self._wait(stream_done=done, source=source, poll_estop=poll_estop)
        except KeyboardInterrupt:
            source.trip("Ctrl+C")
            raise
        finally:
            stream.stop()
            stream.close()
        if problems:
            msg = f"audio device reported problems during the measurement: {problems}"
            raise RecordingError(msg)
        selected: NDArray[np.float64] = recorded[:, list(inputs)]
        return selected

    def _wait(
        self,
        *,
        stream_done: threading.Event,
        source: SafeBlockSource,
        poll_estop: Callable[[], bool],
    ) -> None:
        while not stream_done.wait(ESTOP_POLL_INTERVAL_S):
            if poll_estop():
                source.trip("keyboard E-STOP")
            if source.stopped:
                _LOGGER.warning("E-STOP: stimulus silenced, stopping the stream")
                stream_done.wait(_FLUSH_BLOCKS * self._block_frames / self._fs_hz)
                return
