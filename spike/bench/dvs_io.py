"""Dante Virtual Soundcard through ``sounddevice``: one full-duplex stream per measurement.

``sounddevice`` is imported inside ``play_and_record`` only (CLAUDE.md §2), so the rest of the
bench code and its tests run on machines without PortAudio. Output and input share one stream,
so they are sample-synchronous. The callback asks the E-STOP-gated source for every block; the
main thread polls the keyboard E-STOP while the stream runs.
"""

from __future__ import annotations

import logging
import threading
import time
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
# A stream gets this long beyond its own duration before it is declared stalled.
STREAM_TIMEOUT_MARGIN_S: Final = 5.0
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

    def __init__(
        self, *, name: str, fs_hz: float, block_frames: int, dante_latency_s: float
    ) -> None:
        """Remember the device settings; nothing is opened until a measurement.

        Args:
            name: Substring of the device name.
            fs_hz: Sample rate; must match the Dante network.
            block_frames: Frames per callback block.
            dante_latency_s: Receive latency of the DVS -> Tesira flow (Dante Controller); part
                of the E-STOP time budget.
        """
        self._name = name
        self._fs_hz = fs_hz
        self._block_frames = block_frames
        self._dante_latency_s = dante_latency_s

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

        Any error inside the audio callback trips the E-STOP, silences the output and is raised
        here as ``RecordingError`` (it is never swallowed). A stream that stops delivering
        blocks (lost DVS or network) is abandoned after ``STREAM_TIMEOUT_MARGIN_S``.

        Raises:
            DeviceNotFoundError: If the device is not found.
            LatencyBudgetError: If the E-STOP time budget would be exceeded.
            RecordingError: If the callback failed, the device reported dropped samples, the
                stream stalled or the recording is incomplete. Not raised after an E-STOP: the
                caller sees ``source.stopped`` and discards the recording.
        """
        import sounddevice as sd  # noqa: PLC0415 - lazy: PortAudio only where audio is used

        del route  # routing is done by hand on Tesira
        n_in = max(inputs) + 1
        n_out = output + 1
        index = select_device(sd.query_devices(), self._name, n_inputs=n_in, n_outputs=n_out)
        recorder = _Recorder(
            source=source,
            output=output,
            n_frames=n_frames,
            n_inputs=n_in,
            stop=sd.CallbackStop,
            abort=sd.CallbackAbort,
        )
        done = threading.Event()

        stream = sd.Stream(
            device=(index, index),
            samplerate=self._fs_hz,
            blocksize=self._block_frames,
            channels=(n_in, n_out),
            dtype="float32",
            latency="low",
            callback=recorder.callback,
            finished_callback=done.set,
        )
        try:
            check_latency_budget(
                block_frames=self._block_frames,
                fs_hz=self._fs_hz,
                output_latency_s=float(stream.latency[1]),
                extra_latency_s=ESTOP_POLL_INTERVAL_S + self._dante_latency_s,
            )
            stream.start()
            self._wait(
                stream_done=done,
                source=source,
                poll_estop=poll_estop,
                timeout_s=n_frames / self._fs_hz + STREAM_TIMEOUT_MARGIN_S,
            )
        except KeyboardInterrupt:
            source.trip("Ctrl+C")
            raise
        finally:
            stream.stop()
            stream.close()
        return recorder.result(inputs)

    def _wait(
        self,
        *,
        stream_done: threading.Event,
        source: SafeBlockSource,
        poll_estop: Callable[[], bool],
        timeout_s: float,
    ) -> None:
        deadline = time.monotonic() + timeout_s
        while not stream_done.wait(ESTOP_POLL_INTERVAL_S):
            if poll_estop():
                source.trip("keyboard E-STOP")
            if source.stopped:
                _LOGGER.warning("E-STOP: stimulus silenced, stopping the stream")
                stream_done.wait(_FLUSH_BLOCKS * self._block_frames / self._fs_hz)
                return
            if time.monotonic() > deadline:
                source.trip("audio stream stalled")
                msg = "audio stream stopped delivering blocks (DVS or network lost?)"
                raise RecordingError(msg)


class _Recorder:
    """State and callback of one stream: fills the output, stores the input, keeps errors."""

    def __init__(
        self,
        *,
        source: SafeBlockSource,
        output: int,
        n_frames: int,
        n_inputs: int,
        stop: type[BaseException],
        abort: type[BaseException],
    ) -> None:
        self._source = source
        self._output = output
        self._n_frames = n_frames
        self._stop = stop
        self._abort = abort
        self.recorded = np.zeros((n_frames, n_inputs))
        self.position = 0
        self.problems: list[str] = []
        self.errors: list[BaseException] = []

    def callback(self, indata: Any, outdata: Any, frames: int, time_info: Any, status: Any) -> None:  # noqa: ANN401 - sounddevice types
        """PortAudio callback; never lets an error pass silently (sounddevice only prints it)."""
        del time_info
        try:
            if status:
                self.problems.append(str(status))
            self._source.fill(outdata, channel=self._output)
            take = min(frames, self._n_frames - self.position)
            self.recorded[self.position : self.position + take] = indata[:take]
            self.position += take
        except BaseException as exc:
            self.errors.append(exc)
            self._source.trip(f"error in the audio callback: {exc!r}")
            outdata.fill(0.0)
            raise self._abort from exc
        if self.position >= self._n_frames:
            raise self._stop

    def result(self, inputs: Sequence[int]) -> NDArray[np.float64]:
        """The recording of ``inputs``, or the error that makes it unusable.

        After an E-STOP the (partial) recording is returned and the caller, seeing
        ``source.stopped``, discards it; the E-STOP is not hidden behind device problems.
        """
        if self.errors:
            msg = f"error in the audio callback: {self.errors[0]!r}"
            raise RecordingError(msg) from self.errors[0]
        selected: NDArray[np.float64] = self.recorded[:, list(inputs)]
        if self._source.stopped:
            return selected
        if self.problems:
            msg = f"audio device reported problems during the measurement: {self.problems}"
            raise RecordingError(msg)
        if self.position < self._n_frames:
            msg = f"recording incomplete: {self.position} of {self._n_frames} frames"
            raise RecordingError(msg)
        return selected
