"""A software feedback loop on the Scarlett: microphone -> G -> CL_Master -> loudspeaker, in the PC.

Task 1.5, PR 3 (decision Q9): try the detector, the procedure and the prediction on real sound
before the Tesira bench exists. The loop closes inside the audio callback, so a trip silences
the loudspeaker at the next block (10.7 ms at 512 frames), without any TTP command. Not gate
evidence: there is no MXA920 and no Tesira in the loop (ADR-0002).

Loop model. The callback writes output sample ``n`` from input sample ``n`` of the same block,
so the loop runs from output index to input index: DA, Monitor knob, loudspeaker, air,
microphone, preamp, AD and the device round trip. The probe measures exactly that, digital to
digital: ``H_loop = mic / played`` (the sweep as written to the output), in the same stream just
before the ring-outs. Then the open loop is ``L(f) = 10^(master/20) · g · e^(-j2πfd) · H_loop(f)``
with ``g``, ``d`` the crosspoint level and delay: G of ``lobe_to_zone`` with
``common_latency_ms = 0``. H against the loopback (``measure-h``) would be wrong here: it divides
out the loopback path (Output 2 level, Line In 3 gain), which is not in the loop.

The loopback (Output 2 -> Line In 3) gives the device round trip ``T_rt`` for the report and a
check: the stream stays open for the whole session, the runs must agree on ``T_rt``, and after
the probe any device problem (which can shift inputs against outputs) trips.

Safety (CLAUDE.md §6, ADR-0016), all in the callback, independent of the main thread:

- E-STOP: once the guard is tripped the output is silent and CL_Master stays muted, even after
  a reset; only a new ``set_master_db`` reopens the loop.
- Ceiling: an output sample above the zone-stimulus ceiling trips (the loop is never clipped or
  limited: a limiter would hide the threshold, B16).
- The main thread runs the feedback detector on the recorded blocks; if it falls more than
  ``lag_limit_frames`` behind an open loop, the callback trips.
- A device problem (over- or underflow) while the loop is open trips.
- Mute is immediate; any other level change fades over one block (no click; the dB step itself
  is planned by ``plan_ramp`` in ``bench.ringout``).
"""

from __future__ import annotations

import collections
import enum
import math
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from bench.analysis import NO_SIGNAL_PNR_DB, analyse_run
from bench.config import BenchConfig
from bench.console import Operator
from bench.devices import EmergencyStoppedError, RecordingError
from bench.dvs_io import select_device
from bench.measure_h import h_metadata, save_run, stimulus
from bench.safe_player import SafeBlockSource, check_latency_budget
from clarivo.application import OutputPath, SafetyGuard
from clarivo.application.feedback_detector import DEFAULT_DETECTOR_SETTINGS

_DB_PER_AMPLITUDE_DECADE: Final = 20.0


class LoopError(RuntimeError):
    """The software loop cannot do what was asked, or its audio stream failed."""


class _Mode(enum.Enum):
    IDLE = "idle"  # silent, nothing recorded
    PROBE = "probe"  # a SafeBlockSource plays, everything is recorded
    LOOP = "loop"  # the loop runs (muted or not), everything is recorded


class LoopProcessor:
    """What the audio callback does, block by block; the main thread drives it.

    The main thread sets the mode, the crosspoints and CL_Master, and reads the recording with
    ``take``. Attribute writes from the main thread are single reference assignments, atomic
    under the GIL; the recording queue has its own lock.
    """

    def __init__(
        self,
        *,
        guard: SafetyGuard,
        lobe_columns: tuple[int, ...],
        record_columns: tuple[int, ...],
        output_channel: int,
        output_ceiling_dbfs: float,
        lag_limit_frames: int,
        muted_backlog_frames: int,
    ) -> None:
        """Create an idle processor.

        Args:
            guard: Session safety guard.
            lobe_columns: Device input columns of the lobes that feed the loop, in lobe order.
            record_columns: Device input columns returned by ``take``, in that order.
            output_channel: Device output column of the zone.
            output_ceiling_dbfs: Peak output above which the callback trips.
            lag_limit_frames: Unread frames above which an open loop trips.
            muted_backlog_frames: Unread frames kept while the loop is muted (the newest).
        """
        self._guard = guard
        self._lobe_columns = list(lobe_columns)
        self._record_columns = list(record_columns)
        self._output = output_channel
        self._ceiling = 10 ** (output_ceiling_dbfs / _DB_PER_AMPLITUDE_DECADE)
        self._lag_limit = lag_limit_frames
        self._muted_backlog = muted_backlog_frames
        self._mode = _Mode.IDLE
        self._source: SafeBlockSource | None = None
        n_lobes = len(self._lobe_columns)
        self._crosspoints: tuple[NDArray[np.float64], NDArray[np.int64]] = (
            np.zeros(n_lobes),
            np.zeros(n_lobes, dtype=np.int64),
        )
        self._memory = np.zeros((n_lobes, 0))
        self._target = 0.0  # linear CL_Master; 0 = muted
        self._applied = 0.0
        self._queue: collections.deque[NDArray[np.float64]] = collections.deque()
        self._queued_frames = 0
        self._ready = threading.Condition()
        self._pending = np.zeros((0, len(self._record_columns)))
        self._latency_locked = False
        self.problems: list[str] = []
        self.error: BaseException | None = None

    @property
    def muted(self) -> bool:
        """True while CL_Master is muted."""
        return self._target == 0.0

    @property
    def backlog_frames(self) -> int:
        """Recorded frames not read yet (whole blocks in the queue)."""
        with self._ready:
            return self._queued_frames

    # --- main thread -------------------------------------------------------------------------

    def idle(self) -> None:
        """Silence, stop recording and forget what was not read."""
        self._target = 0.0
        self._mode = _Mode.IDLE
        self._source = None
        self._flush()

    def start_probe(self, source: SafeBlockSource) -> None:
        """Play ``source`` (loop muted) and record from the next block on."""
        self._target = 0.0
        self._flush()
        self._source = source
        self._mode = _Mode.PROBE

    def set_crosspoints(
        self, *, gains: NDArray[np.float64], delays_samples: NDArray[np.int64]
    ) -> None:
        """Mute CL_Master, then set G at CL_Master = 0 dB and run the loop (muted).

        Args:
            gains: Linear crosspoint gain per lobe (0 = off).
            delays_samples: Crosspoint delay per lobe, whole samples, >= 0.

        Raises:
            LoopError: If the shapes do not match the lobes or a delay is negative.
        """
        n_lobes = len(self._lobe_columns)
        if gains.shape != (n_lobes,) or delays_samples.shape != (n_lobes,):
            msg = f"need one gain and one delay per lobe ({n_lobes})"
            raise LoopError(msg)
        if np.any(delays_samples < 0):
            msg = "crosspoint delays must be >= 0 samples"
            raise LoopError(msg)
        # Mute first: the callback reads the crosspoints before CL_Master, so a block that sees
        # the new crosspoints also sees the mute. The callback sizes its own delay memory.
        self.mute()
        self._crosspoints = (gains.astype(np.float64), delays_samples.astype(np.int64))
        self._source = None
        self._mode = _Mode.LOOP

    def set_master_db(self, master_db: float) -> None:
        """Set CL_Master; from mute, what was recorded while muted is dropped first.

        Raises:
            LoopError: If the loop is not running (no crosspoints set).
            EmergencyStoppedError: If the guard is tripped.
        """
        if self._mode is not _Mode.LOOP:
            msg = "set the crosspoints before CL_Master"
            raise LoopError(msg)
        if self._guard.is_tripped():
            raise EmergencyStoppedError(self._guard.trip_reason or "E-STOP")
        if self.muted:
            self._flush()
        self._target = 10 ** (master_db / _DB_PER_AMPLITUDE_DECADE)

    def lock_latency(self) -> None:
        """From now on any device problem trips: the round trip was measured and must not move.

        An over- or underflow can shift the inputs against the outputs by a block on some host
        APIs, which would silently invalidate the loop model.
        """
        self._latency_locked = True

    def mute(self) -> None:
        """Mute CL_Master from the next block on, without a fade."""
        self._target = 0.0

    def take(self, n_frames: int, *, timeout_s: float) -> NDArray[np.float64]:
        """The next ``n_frames`` recorded frames, ``(n_frames, len(record_columns))``.

        Raises:
            LoopError: If the callback failed, or no block arrived within ``timeout_s`` (the
                guard is tripped: a stalled stream cannot be trusted to be silent).
        """
        parts = [self._pending]
        have = self._pending.shape[0]
        while have < n_frames:
            block = self._next_block(timeout_s)
            parts.append(block)
            have += block.shape[0]
        joined = np.concatenate(parts)
        self._pending = joined[n_frames:]
        return joined[:n_frames]

    def _next_block(self, timeout_s: float) -> NDArray[np.float64]:
        with self._ready:
            if not self._ready.wait_for(
                lambda: bool(self._queue) or self.error is not None, timeout=timeout_s
            ):
                self._guard.trip("audio stream stalled")
                msg = "audio stream stopped delivering blocks (device lost?)"
                raise LoopError(msg)
            if self.error is not None:
                msg = f"error in the audio callback: {self.error!r}"
                raise LoopError(msg) from self.error
            block = self._queue.popleft()
            self._queued_frames -= block.shape[0]
            return block

    def _flush(self) -> None:
        with self._ready:
            self._queue.clear()
            self._queued_frames = 0
            self._pending = np.zeros((0, len(self._record_columns)))

    # --- audio thread ------------------------------------------------------------------------

    def callback(
        self,
        indata: NDArray[Any],
        outdata: NDArray[Any],
        frames: int,
        time_info: object,
        status: object,
    ) -> None:
        """PortAudio callback. Any error trips, leaves the output silent and is re-raised."""
        del time_info
        try:
            self._process(np.asarray(indata, dtype=np.float64), outdata, frames, str(status))
        except BaseException as exc:
            self.error = exc
            self._guard.trip(f"error in the audio callback: {exc!r}")
            self._target = self._applied = 0.0
            outdata.fill(0.0)
            with self._ready:
                self._ready.notify_all()
            raise

    def _process(
        self, indata: NDArray[np.float64], outdata: NDArray[Any], frames: int, status: str
    ) -> None:
        # Read the crosspoints before CL_Master (see set_crosspoints).
        crosspoints = self._crosspoints
        is_open = self._target > 0.0 or self._applied > 0.0
        if status:
            self.problems.append(status)
            if self._latency_locked or (is_open and self._mode is _Mode.LOOP):
                self._guard.trip(f"audio device problem in the loop session: {status}")
        mode = self._mode
        if mode is not _Mode.IDLE:
            self._record(indata[:, self._record_columns], loop=mode is _Mode.LOOP, is_open=is_open)
        lobes = indata[:, self._lobe_columns].T
        out = np.zeros(frames)
        if self._guard.is_tripped():
            self._target = self._applied = 0.0
        if mode is _Mode.PROBE and self._source is not None:
            out = self._source.next_block(frames)
        elif mode is _Mode.LOOP:
            out = self._loop(lobes, frames, crosspoints)
        self._remember(lobes, crosspoints)
        if np.max(np.abs(out), initial=0.0) > self._ceiling:
            self._guard.trip(
                f"loop output {_DB_PER_AMPLITUDE_DECADE * np.log10(np.max(np.abs(out))):.1f} dBFS "
                "above the ceiling"
            )
            self._target = self._applied = 0.0
            out = np.zeros(frames)
        outdata.fill(0.0)
        outdata[:, self._output] = out

    def _record(self, block: NDArray[np.float64], *, loop: bool, is_open: bool) -> None:
        """Queue a block. A probe keeps everything (its reader takes the whole stimulus)."""
        with self._ready:
            self._queue.append(block.copy())
            self._queued_frames += block.shape[0]
            if loop and is_open and self._queued_frames > self._lag_limit:
                self._guard.trip("feedback detector fell behind the open loop")
            elif loop and not is_open:
                while self._queued_frames > self._muted_backlog and len(self._queue) > 1:
                    dropped = self._queue.popleft()
                    self._queued_frames -= dropped.shape[0]
            self._ready.notify_all()

    def _loop(
        self,
        lobes: NDArray[np.float64],
        frames: int,
        crosspoints: tuple[NDArray[np.float64], NDArray[np.int64]],
    ) -> NDArray[np.float64]:
        target = self._target
        if target == 0.0:
            self._applied = 0.0
            return np.zeros(frames)
        gain = self._applied + (target - self._applied) * np.arange(1, frames + 1) / frames
        self._applied = target
        gains, delays = crosspoints
        history = np.concatenate([self._sized_memory(delays), lobes], axis=1)
        end = history.shape[1]
        mix = np.zeros(frames)
        for k in np.flatnonzero(gains):
            d = int(delays[k])
            mix += gains[k] * history[k, end - frames - d : end - d]
        return gain * mix

    def _sized_memory(self, delays: NDArray[np.int64]) -> NDArray[np.float64]:
        """The delay memory, grown (zeros before the oldest sample) to the longest delay.

        Only the callback touches the memory, so a crosspoint change on the main thread can
        never leave it shorter than a delay.
        """
        longest = int(delays.max(initial=0))
        if self._memory.shape[1] < longest:
            grown = np.zeros((self._memory.shape[0], longest))
            if self._memory.shape[1]:
                grown[:, -self._memory.shape[1] :] = self._memory
            self._memory = grown
        return self._memory

    def _remember(
        self,
        lobes: NDArray[np.float64],
        crosspoints: tuple[NDArray[np.float64], NDArray[np.int64]],
    ) -> None:
        memory = self._sized_memory(crosspoints[1])
        keep = memory.shape[1]
        if keep:
            self._memory = np.concatenate([memory, lobes], axis=1)[:, -keep:]


# --- the stream and the session ----------------------------------------------------------------

# The open loop trips when the detector (main thread) is this far behind the audio: a quarter
# second at most passes between a howl reaching the microphone and the detector seeing it, on
# top of the detector's own windows. 0.25 s is 23 blocks of 512: no hiccup of a normal laptop
# comes near it.
LAG_LIMIT_S: Final = 0.25
# While CL_Master is muted only the newest 0.1 s is kept: the ring-out reads while muted only to
# let the room settle, and nothing older than that is of use when the loop opens.
MUTED_BACKLOG_S: Final = 0.1
# A read waits this long for a block before the stream is declared stalled (and the guard trips).
STALL_TIMEOUT_S: Final = 1.0
# Frames read at a time while a probe plays, so the E-STOP key is polled every 10.7 ms at 48 kHz.
PROBE_READ_FRAMES: Final = 512
# Two runs of the probe must agree on the round trip within this many samples. The estimate is
# sub-sample; a whole-sample change means the device re-buffered and H_loop's phase is stale.
ROUND_TRIP_TOLERANCE_SAMPLES: Final = 1.0
M23_NAME: Final = "M23"
_MS_PER_S: Final = 1e3
# A delay in ms must land on a sample to within this many samples (ms values rounded in TOML).
_WHOLE_SAMPLE_TOLERANCE: Final = 1e-6


# Margin between the microphone level at which the detector trips (its ceiling) and the output
# ceiling, so a howl trips the detector, which records a ring, before the output ceiling, which
# only stops the session. The output is the sum over the lobes of the lobe signal times CL_Master
# times a crosspoint of at most 0 dB (apply_crosspoints refuses more); N coherent lobes add
# 20·log10 N dB. So CL_Master <= output ceiling - detector ceiling - 20·log10 N - 1 dB keeps
# the output under its ceiling while every microphone is under the detector's.
CEILING_ORDER_MARGIN_DB: Final = 1.0


def scarlett_max_master_db(guard: SafetyGuard, *, n_lobes: int) -> float:
    """Highest CL_Master of the Scarlett loop: the detector's ceiling must trip first.

    Args:
        guard: Session guard (output ceiling).
        n_lobes: Lobes that feed the loop, >= 1.
    """
    return (
        guard.ceilings.ceiling_dbfs(OutputPath.ZONE_STIMULUS)
        - DEFAULT_DETECTOR_SETTINGS.ceiling_dbfs
        - _DB_PER_AMPLITUDE_DECADE * math.log10(n_lobes)
        - CEILING_ORDER_MARGIN_DB
    )


def whole_samples(delay_ms: float, fs_hz: float) -> int:
    """A crosspoint delay in whole samples; the software loop delays by whole samples only.

    Raises:
        LoopError: If the delay is not a whole number of samples (so the model's G is exact).
    """
    samples = delay_ms * fs_hz / _MS_PER_S
    if abs(samples - round(samples)) > _WHOLE_SAMPLE_TOLERANCE:
        msg = f"crosspoint delay {delay_ms} ms is not a whole number of samples at {fs_hz:g} Hz"
        raise LoopError(msg)
    return round(samples)


class ScarlettLoop:
    """The software loop on one full-duplex stream: a ``RingoutRig`` and the probe's recorder.

    Use as a context manager: the stream opens on entry and stays open for the whole session,
    so the round trip measured by the probe is the loop's; on exit CL_Master is muted and the
    stream closed. ``sounddevice`` is imported on entry only (CLAUDE.md §2).

    Device columns: the zone is ``stimulus_output``; ``loopback_input``, ``m23_input`` and the
    lobes are recorded; the lobes feed the loop.
    """

    def __init__(self, config: BenchConfig, *, guard: SafetyGuard) -> None:
        """Prepare the loop of a one-zone Scarlett configuration; nothing opens yet.

        Raises:
            LoopError: If the configuration has more than one zone (one loudspeaker output).
        """
        if len(config.zones) != 1:
            msg = f"the Scarlett loop drives one zone, the configuration has {len(config.zones)}"
            raise LoopError(msg)
        self._config = config
        self._guard = guard
        self._lobes = tuple(lobe.name for lobe in config.lobes)
        self._zone = config.zones[0]
        lobe_inputs = tuple(lobe.input for lobe in config.lobes)
        self._n_inputs = max(config.loopback_input, config.m23_input, *lobe_inputs) + 1
        self._n_outputs = config.stimulus_output + 1
        self.processor = LoopProcessor(
            guard=guard,
            lobe_columns=lobe_inputs,
            record_columns=(config.loopback_input, config.m23_input, *lobe_inputs),
            output_channel=config.stimulus_output,
            output_ceiling_dbfs=guard.ceilings.ceiling_dbfs(OutputPath.ZONE_STIMULUS),
            lag_limit_frames=round(LAG_LIMIT_S * config.fs_hz),
            muted_backlog_frames=round(MUTED_BACKLOG_S * config.fs_hz),
        )
        self._stream: Any = None
        self._abort: type[BaseException] = RuntimeError

    def __enter__(self) -> ScarlettLoop:
        """Open and start the stream (silent, idle).

        Raises:
            DeviceNotFoundError: If the device is not found.
            LatencyBudgetError: If the E-STOP time budget would be exceeded.
        """
        import sounddevice as sd  # noqa: PLC0415 - lazy: PortAudio only where audio is used

        config = self._config
        index = select_device(
            sd.query_devices(),
            config.device_name,
            n_inputs=self._n_inputs,
            n_outputs=self._n_outputs,
        )
        self._abort = sd.CallbackAbort
        stream = sd.Stream(
            device=(index, index),
            samplerate=config.fs_hz,
            blocksize=config.block_frames,
            channels=(self._n_inputs, self._n_outputs),
            dtype="float32",
            latency="low",
            callback=self._callback,
        )
        try:
            # Budget from the key press to silence: the E-STOP key is polled once per detector
            # block (bench.ringout.LISTEN_BLOCK_FRAMES = 512), then one device block and the
            # output latency.
            check_latency_budget(
                block_frames=config.block_frames,
                fs_hz=config.fs_hz,
                output_latency_s=float(stream.latency[1]),
                extra_latency_s=PROBE_READ_FRAMES / config.fs_hz,
            )
            stream.start()
        except BaseException:
            stream.close()
            raise
        self._stream = stream
        return self

    def __exit__(self, *exc: object) -> None:
        """Mute, then stop and close the stream."""
        self.processor.mute()
        self.processor.idle()
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    def _callback(
        self,
        indata: NDArray[Any],
        outdata: NDArray[Any],
        frames: int,
        time_info: object,
        status: object,
    ) -> None:
        try:
            self.processor.callback(indata, outdata, frames, time_info, status)
        except Exception as exc:
            # sounddevice only prints other exceptions; the processor has kept and tripped it.
            raise self._abort from exc

    @property
    def backlog_frames(self) -> int:
        """Recorded frames not read yet."""
        return self.processor.backlog_frames

    # --- RingoutRig --------------------------------------------------------------------------

    @property
    def microphones(self) -> tuple[str, ...]:
        """Recorded channel names: the lobes, then the M23."""
        return (*self._lobes, M23_NAME)

    @property
    def fs_hz(self) -> float:
        """Sample rate."""
        return self._config.fs_hz

    def apply_crosspoints(self, crosspoints: Mapping[tuple[str, str], tuple[float, float]]) -> None:
        """Mute, then set G at CL_Master = 0 dB: ``(zone, lobe) -> (level_db, delay_ms)``.

        Raises:
            LoopError: If a name is unknown, a level is above 0 dB (see
                ``CEILING_ORDER_MARGIN_DB``) or a delay is not a whole sample.
        """
        gains = np.zeros(len(self._lobes))
        delays = np.zeros(len(self._lobes), dtype=np.int64)
        for (zone, lobe), (level_db, delay_ms) in crosspoints.items():
            if zone != self._zone or lobe not in self._lobes:
                msg = f"unknown crosspoint ({zone}, {lobe})"
                raise LoopError(msg)
            if level_db > 0.0:
                msg = (
                    f"crosspoint ({zone}, {lobe}) at {level_db:+g} dB: "
                    "the Scarlett loop takes <= 0 dB"
                )
                raise LoopError(msg)
            k = self._lobes.index(lobe)
            gains[k] = 10 ** (level_db / _DB_PER_AMPLITUDE_DECADE)
            delays[k] = whole_samples(delay_ms, self.fs_hz)
        self.processor.set_crosspoints(gains=gains, delays_samples=delays)

    def set_master_db(self, master_db: float) -> None:
        """Set CL_Master (unmuted); the level is set in the same step as the unmute."""
        self.processor.set_master_db(master_db)

    def mute_master(self) -> None:
        """Mute CL_Master from the next block on."""
        self.processor.mute()

    def record(self, n_frames: int) -> NDArray[np.float64]:
        """The next ``n_frames`` of the lobes then the M23, ``(n_frames, channels)``."""
        taken = self.processor.take(n_frames, timeout_s=STALL_TIMEOUT_S)
        return np.concatenate([taken[:, 2:], taken[:, 1:2]], axis=1)

    # --- probe -------------------------------------------------------------------------------

    def play_and_record(
        self, source: SafeBlockSource, *, n_frames: int, poll_estop: Callable[[], bool]
    ) -> NDArray[np.float64]:
        """Play ``source`` with the loop muted; record the loopback, the M23 and the lobes.

        Returns:
            ``(n_frames, 2 + lobes)``: loopback, M23, lobes (the columns ``analyse_run`` wants).
            After an E-STOP the partial recording is returned; the caller sees
            ``source.stopped``.

        Raises:
            RecordingError: If the device reported a problem or the stream failed.
        """
        n_problems = len(self.processor.problems)
        self.processor.start_probe(source)
        parts = []
        try:
            remaining = n_frames
            while remaining > 0:
                if poll_estop():
                    source.trip("keyboard E-STOP")
                if source.stopped:
                    break
                n = min(PROBE_READ_FRAMES, remaining)
                parts.append(self.processor.take(n, timeout_s=STALL_TIMEOUT_S))
                remaining -= n
        except LoopError as exc:
            raise RecordingError(str(exc)) from exc
        finally:
            self.processor.idle()
        recording = np.concatenate(parts) if parts else np.zeros((0, 2 + len(self._lobes)))
        problems = self.processor.problems[n_problems:]
        if problems and not source.stopped:
            msg = f"audio device reported problems during the measurement: {problems}"
            raise RecordingError(msg)
        return recording


@dataclass(frozen=True, slots=True)
class LoopMeasurement:
    """H and the round trip of the software loop, measured in its own stream.

    Attributes:
        freqs_hz: Frequency axis of ``h``.
        h: ``H_loop``, complex mean of the runs, zone -> lobe from the played sweep (output
            index) to the recorded lobe (input index), ``(freqs, lobes, 1)``; unsmoothed. It
            contains the device round trip.
        round_trip_s: Device round trip (output index -> input index), mean of the runs.
        round_trips_s: Round trip of each run.
        lobe_pnr_db: Lowest peak-to-noise ratio of each lobe over the runs.
    """

    freqs_hz: NDArray[np.float64]
    h: NDArray[np.complex128]
    round_trip_s: float
    round_trips_s: tuple[float, ...]
    lobe_pnr_db: NDArray[np.float64]


def measure_loop(
    config: BenchConfig,
    *,
    rig: ScarlettLoop,
    operator: Operator,
    guard: SafetyGuard,
    out_dir: Path,
    started: datetime,
) -> LoopMeasurement | None:
    """Measure H and the round trip on the open stream, ``n_repeats`` sweeps (loop muted).

    Each run is saved like a ``measure-h`` run (against the loopback, for comparison with the
    other bench files); the loop's H is the same recording analysed against the played sweep.

    Returns:
        The measurement, or None if the operator declined.

    Raises:
        EmergencyStoppedError: If the E-STOP stopped a sweep.
        LoopError: If the round trip changed between runs or a lobe carries no signal.
        RecordingError: If the device reported a problem or the stream failed during a sweep.
    """
    zone = config.zones[0]
    question = (
        f"Phát sweep {config.zone_stimulus_dbfs:.1f} dBFS đỉnh {config.n_repeats} lần để đo H và "
        "trễ khứ hồi của vòng (CL_Master đang mute)?"
    )
    if not operator.confirm(question):
        operator.say("Đã huỷ, không phát gì.")
        return None
    signal = stimulus(config)
    names = (M23_NAME, *(lobe.name for lobe in config.lobes))
    runs = []
    loop_runs: list[NDArray[np.complex128]] = []
    for run in range(config.n_repeats):
        source = SafeBlockSource(
            signal, guard=guard, path=OutputPath.ZONE_STIMULUS, level_dbfs=config.zone_stimulus_dbfs
        )
        recording = rig.play_and_record(
            source, n_frames=signal.size, poll_estop=operator.poll_estop
        )
        if source.stopped:
            raise EmergencyStoppedError(guard.trip_reason or "E-STOP")
        analysis = analyse_run(
            recording,
            played=source.signal,
            channel_names=names,
            sweep=config.sweep,
            noise_window_s=config.noise_window_s,
        )
        metadata = h_metadata(
            config, started=started, zone=zone, level_dbfs=config.zone_stimulus_dbfs
        )
        metadata.update(
            {"measurement": "H (Scarlett loop)", "round_trip_s": analysis.loopback_delay_s}
        )
        save_run(analysis, out_dir=out_dir, stem=f"{zone}_run{run + 1}", metadata=metadata)
        runs.append(analysis)
        # The same recording with the played sweep in place of the loopback: mic / played.
        loop_runs.append(
            analyse_run(
                np.column_stack([source.signal, recording[:, 1:]]),
                played=source.signal,
                channel_names=names,
                sweep=config.sweep,
                noise_window_s=config.noise_window_s,
            ).values[:, 1:]
        )
        operator.say(
            f"  lần {run + 1}/{config.n_repeats}: trễ khứ hồi "
            f"{analysis.loopback_delay_s * _MS_PER_S:.3f} ms"
        )
    round_trips = tuple(run.loopback_delay_s for run in runs)
    if (max(round_trips) - min(round_trips)) * config.fs_hz > ROUND_TRIP_TOLERANCE_SAMPLES:
        msg = (
            f"round trip changed between runs ({[f'{t * _MS_PER_S:.3f}' for t in round_trips]} "
            "ms): the device re-buffered, the loop latency is not known"
        )
        raise LoopError(msg)
    lobe_pnr = np.min(np.stack([run.pnr_db[1:] for run in runs]), axis=0)
    silent = [
        name for name, pnr in zip(names[1:], lobe_pnr, strict=True) if not pnr >= NO_SIGNAL_PNR_DB
    ]
    if silent:
        msg = (
            f"no signal on lobe {', '.join(silent)} (PNR < {NO_SIGNAL_PNR_DB:g} dB): "
            "check the wiring"
        )
        raise LoopError(msg)
    h = np.stack(loop_runs).mean(axis=0, dtype=np.complex128)
    return LoopMeasurement(
        freqs_hz=runs[0].freqs_hz,
        h=h[..., np.newaxis],
        round_trip_s=float(np.mean(round_trips)),
        round_trips_s=round_trips,
        lobe_pnr_db=lobe_pnr,
    )
