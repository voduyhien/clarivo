"""The bench simulator's sound card: DVS on a virtual room behind a ``SimDsp`` (task 2.4 PR 3).

``SimAudioIO`` implements the ``AudioIO`` port. What it records is what the real bench would
record, following ``docs/spec/tesira-template.md``:

- the DVS stimulus goes through ``CL_MeasRouter`` and ``CL_MeasMute`` to a zone (all its output
  channels), one output channel, or the talker simulator (``CL_TalkerOut``);
- each output channel passes ``CL_SpkLevel_<j>`` and its cable (``SimWiring``) to its
  loudspeakers; the room adds S at the M23 and H at the lobes, D and M from the talker;
- the lobes arrive straight from the MXA920 over Dante; the M23 through ``CL_MeasIn``; the
  loopback is the stimulus through ``CL_LoopbackRef``;
- with ``CL_Master`` unmuted the voice-lift loop is closed: the lobes go through G (read back
  from ``SimDsp``) to the zones, and back through H (``ClosedLoop``);
- every input has its own pink noise floor; every input clips at full scale.

Timing (ADR-0016): the source is asked for one block per callback, and the route, the mutes
and the levels on the measurement path are read on every block, so an E-STOP mute or a silent
source acts from the next block. G, H and the loop's loudspeaker levels are read once per call;
``CL_Master``'s mute is read per block. Each call starts from a quiet room.

Level: 1 FS at the DVS output is 1 FS at the loudspeaker (decision S4); the stored matrices are
FS/FS ratios (ADR-0012). PEQ and the band filter are not applied (S3).
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final

import numpy as np
import scipy.signal
from numpy.typing import NDArray

from clarivo.adapters.sim.closed_loop import ClosedLoop
from clarivo.adapters.sim.errors import InvalidSimulationParameterError
from clarivo.adapters.sim.sim_dsp import SimDsp
from clarivo.adapters.sim.virtual_room import ImpulseResponses, RoomPaths
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.domain.people import MeasurementPointId, SeatId, TalkerPositionId
from clarivo.domain.room import Room
from clarivo.model.dsp_matrix import DspMatrixSettings
from clarivo.ports.audio import BlockCallback, PlayRecordRequest, Recording, StimulusSource
from clarivo.ports.cancellation import CancelToken, Progress, ProgressCallback
from clarivo.ports.dsp_controller import LevelPoint, LevelRole, MeasurementRoute, RouteTarget
from clarivo.ports.errors import InvalidPortValueError

# Noise floor of every input (decision S2): pink, -70 dBFS RMS. About 30 dB above a Dante
# converter's own noise and typical of a quiet room picked up by the M23 at measuring gain.
DEFAULT_NOISE_DBFS: Final = -70.0
DEFAULT_BLOCK_FRAMES: Final = 256
FULL_SCALE: Final = 1.0
_AMPLITUDE_DB_FACTOR: Final = 20.0
_POWER_DB_FACTOR: Final = 10.0
_MS_PER_S: Final = 1_000.0
_FIRST_LOBE_INPUT: Final = 2
# Noise is drawn in buffers this long and sliced block by block, so a streamed noise keeps its
# low frequencies (a 256-sample draw has nothing below fs/256). 2^17 samples = 2.7 s at 48 kHz.
_NOISE_BUFFER_SAMPLES: Final = 2**17
# Lower edge of the noise floor: the audio band (IEC 61672-1 weightings start at 10-20 Hz).
PINK_LOW_HZ: Final = 20.0

_MASTER = LevelPoint(LevelRole.MASTER)
_MEAS_MUTE = LevelPoint(LevelRole.MEASUREMENT_MUTE)
_TALKER_OUT = LevelPoint(LevelRole.TALKER_OUTPUT)
_LOOPBACK = LevelPoint(LevelRole.LOOPBACK_REFERENCE)
_MEAS_IN = LevelPoint(LevelRole.MEASUREMENT_INPUT)


def _linear(level_db: float | None) -> float:
    return 0.0 if level_db is None else 10.0 ** (level_db / _AMPLITUDE_DB_FACTOR)


def pink_noise(n_samples: int, rng: np.random.Generator, fs_hz: float) -> NDArray[np.float64]:
    """Unit-RMS pink noise over the audio band: white noise shaped by ``1/sqrt(f)``.

    Equal energy per octave (-3 dB per octave in a narrow-band spectrum) from
    ``PINK_LOW_HZ`` up; nothing below, so a short slice carries no sub-audio drift.
    """
    spectrum = np.fft.rfft(rng.standard_normal(n_samples))
    freqs = np.fft.rfftfreq(n_samples, 1.0 / fs_hz)
    shape = np.zeros_like(freqs)
    audible = freqs >= PINK_LOW_HZ
    shape[audible] = 1.0 / np.sqrt(freqs[audible])
    noise = np.fft.irfft(spectrum * shape, n=n_samples)
    return np.asarray(noise / np.sqrt(np.mean(noise**2)), dtype=np.float64)


class _PinkStream:
    """Independent pink noise on ``n_rows`` inputs, handed out in consecutive slices."""

    def __init__(self, n_rows: int, scale: float, rng: np.random.Generator, fs_hz: float) -> None:
        self._rows, self._scale, self._rng, self._fs_hz = n_rows, scale, rng, fs_hz
        self._buffer = np.zeros((n_rows, 0))

    def take(self, n_frames: int) -> NDArray[np.float64]:
        while self._buffer.shape[1] < n_frames:
            size = max(n_frames, _NOISE_BUFFER_SAMPLES)
            fresh = np.stack([pink_noise(size, self._rng, self._fs_hz) for _ in range(self._rows)])
            self._buffer = np.concatenate([self._buffer, self._scale * fresh], axis=1)
        out, self._buffer = self._buffer[:, :n_frames], self._buffer[:, n_frames:]
        return out


@dataclass(frozen=True, slots=True)
class NoiseFloor:
    """Background noise on every input.

    Attributes:
        level_dbfs: RMS level of each input's noise, dBFS.
        seed: Seed of the first call; each call draws the next noise.
    """

    level_dbfs: float = DEFAULT_NOISE_DBFS
    seed: int = 0

    def __post_init__(self) -> None:
        if not (math.isfinite(self.level_dbfs) and self.level_dbfs < 0.0):
            msg = f"level_dbfs must be finite and below 0 dBFS, got {self.level_dbfs!r}"
            raise InvalidSimulationParameterError(msg)


@dataclass(frozen=True, slots=True)
class SimWiring:
    """Cables between Tesira outputs and loudspeakers, with faults for line-check tests.

    Attributes:
        connections: Tesira output -> the output channel whose loudspeakers its cable really
            reaches; outputs not listed are wired right.
        inverted: Tesira outputs whose cable is wired with reversed polarity.
    """

    connections: Mapping[int, int] = field(default_factory=dict)
    inverted: frozenset[int] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(self, "connections", MappingProxyType(dict(self.connections)))

    def reaches(self, output: int) -> int:
        """Output channel whose loudspeakers ``output`` drives."""
        return self.connections.get(output, output)

    def sign(self, output: int) -> float:
        """+1, or -1 for a reversed cable."""
        return -1.0 if output in self.inverted else 1.0


@dataclass(frozen=True, slots=True)
class DvsLayout:
    """DVS channels (0-based) of the bench (decision S1, a simulator default).

    Attributes:
        lobe_inputs: DVS input of each lobe.
        stimulus_output: DVS output carrying the stimulus into Tesira.
        loopback_input: DVS input of ``CL_LoopbackRef``.
        mic_input: DVS input of the M23 (``CL_MeasIn``).
    """

    lobe_inputs: Mapping[LobeId, int]
    stimulus_output: int = 0
    loopback_input: int = 0
    mic_input: int = 1

    def __post_init__(self) -> None:
        inputs = [self.loopback_input, self.mic_input, *self.lobe_inputs.values()]
        if min(inputs) < 0 or len(set(inputs)) != len(inputs):
            msg = f"every DVS input must be >= 0 and carry one signal, got {inputs}"
            raise InvalidSimulationParameterError(msg)
        object.__setattr__(self, "lobe_inputs", MappingProxyType(dict(self.lobe_inputs)))

    @classmethod
    def default_for(cls, room: Room) -> DvsLayout:
        """Loopback on 0, M23 on 1, then the mapped lobes in channel-map order."""
        lobes = (entry.lobe_id for entry in room.channel_map.lobe_inputs)
        return cls({lobe: i for i, lobe in enumerate(lobes, start=_FIRST_LOBE_INPUT)})


@dataclass
class _Drive:
    """What the measurement path sent, block by block, during one call."""

    stimulus: list[NDArray[np.float64]] = field(default_factory=list)
    loopback_gain: list[float] = field(default_factory=list)
    mic_gain: list[float] = field(default_factory=list)
    master_open: list[float] = field(default_factory=list)
    outputs: list[NDArray[np.float64]] = field(default_factory=list)  # (outputs, block)
    talker: list[NDArray[np.float64]] = field(default_factory=list)


def _row(ids: tuple[object, ...], wanted: object, what: str) -> int:
    if wanted not in ids:
        msg = f"the virtual room has no {what} {wanted}"
        raise InvalidSimulationParameterError(msg)
    return ids.index(wanted)


def _convolve_into(
    out: NDArray[np.float64], signal: NDArray[np.float64], ir: NDArray[np.float64]
) -> None:
    """Add ``signal * ir`` (each row of ``ir`` a path) into ``out`` (rows, frames)."""
    if not np.any(signal):
        return
    full = scipy.signal.fftconvolve(signal[None, :], np.atleast_2d(ir), axes=-1)
    out += full[:, : out.shape[1]]


class SimAudioIO:
    """``AudioIO`` for the bench simulator: no sound leaves the computer."""

    def __init__(
        self,
        room: Room,
        paths: RoomPaths,
        dsp: SimDsp,
        *,
        block_frames: int = DEFAULT_BLOCK_FRAMES,
        output_latency_s: float = 0.0,
        noise: NoiseFloor | None = NoiseFloor(),
        wiring: SimWiring = SimWiring(),
        layout: DvsLayout | None = None,
        realtime: bool = False,
    ) -> None:
        """Put the virtual room behind ``dsp``.

        Args:
            room: The project's room (zones, outputs, lobes, seats, points, talkers).
            paths: ``VirtualRoom(room, …).paths()``.
            dsp: The simulated Tesira whose state routes the stimulus.
            block_frames: Frames per callback; a power of two.
            output_latency_s: Reported output latency (the simulator adds none).
            noise: Noise floor of every input; None for none.
            wiring: Cable faults for line-check tests; right by default.
            layout: DVS channels; ``DvsLayout.default_for(room)`` by default.
            realtime: Hand out blocks at the true block rate, like a sound card's callback:
                needed by ``FeedbackWatch`` and by E-STOP timing tests. Off, a call runs as
                fast as the computer allows.

        Raises:
            InvalidSimulationParameterError: On a bad block size, a wiring to a missing output
                or a layout naming a lobe the room does not have.
        """
        if block_frames < 1 or block_frames & (block_frames - 1):
            msg = f"block_frames must be a power of two, got {block_frames}"
            raise InvalidSimulationParameterError(msg)
        self._outputs = tuple(int(o) for o in paths.s_by_output.column_ids)
        for output in (*wiring.connections, *wiring.connections.values(), *wiring.inverted):
            if output not in self._outputs:
                msg = f"wiring names output {output}, which the room does not have"
                raise InvalidSimulationParameterError(msg)
        self._room = room
        self._paths = paths
        self._dsp = dsp
        self._fs_hz = paths.s.fs_hz
        self._block = block_frames
        self._output_latency_s = output_latency_s
        self._noise = noise
        rng = np.random.default_rng(noise.seed if noise else 0)
        scale = 0.0 if noise is None else 10.0 ** (noise.level_dbfs / _AMPLITUDE_DB_FACTOR)
        self._lobe_noise = _PinkStream(len(paths.h.row_ids), scale, rng, paths.s.fs_hz)
        self._mic_noise = _PinkStream(1, scale, rng, paths.s.fs_hz)
        self._wiring = wiring
        self._layout = layout or DvsLayout.default_for(room)
        self._lobe_ids: tuple[LobeId, ...] = tuple(paths.h.row_ids)
        stray = set(self._layout.lobe_inputs) - set(self._lobe_ids)
        if stray:
            msg = f"DVS layout names lobes the room does not have: {sorted(map(str, stray))}"
            raise InvalidSimulationParameterError(msg)
        self.realtime = realtime
        self._zone_outputs = [
            [self._outputs.index(ch.tesira_output) for ch in zone.output_channels]
            for zone in room.zones
        ]
        self._mic: tuple[str, int] | None = None
        self._talker: int | None = None

    # --- AudioIO properties -------------------------------------------------------------

    @property
    def fs_hz(self) -> float:
        """Sample rate of the virtual room."""
        return self._fs_hz

    @property
    def block_frames(self) -> int:
        """Frames per callback."""
        return self._block

    @property
    def output_latency_s(self) -> float:
        """Reported output latency."""
        return self._output_latency_s

    # --- the engineer's hands -----------------------------------------------------------

    def place_measurement_mic_at_seat(self, seat_id: SeatId) -> None:
        """Put the M23 at a seat's ear point."""
        self._mic = ("seat", _row(self._paths.s.row_ids, seat_id, "seat"))

    def place_measurement_mic_at_point(self, point_id: MeasurementPointId) -> None:
        """Put the M23 at a measurement point."""
        rows = self._paths.point_from_output.row_ids
        self._mic = ("point", _row(rows, point_id, "measurement point"))

    def place_measurement_mic_at_talker_reference(self, talker_id: TalkerPositionId) -> None:
        """Put the M23 1 m in front of a talker position, on its axis (talker reference R)."""
        rows = self._paths.reference_from_talker.row_ids
        self._mic = ("reference", _row(rows, talker_id, "talker reference"))

    def place_talker_simulator(self, talker_id: TalkerPositionId) -> None:
        """Put the talker simulator at a talker position."""
        self._talker = _row(self._paths.m.column_ids, talker_id, "talker position")

    # --- paths --------------------------------------------------------------------------

    def _mic_paths(self) -> tuple[NDArray[np.float64], NDArray[np.float64] | None] | None:
        """IRs output -> M23 (outputs, taps) and talker -> M23 (taps), for the placed M23."""
        if self._mic is None:
            return None
        kind, row = self._mic
        if kind == "seat":
            outputs, talkers = self._paths.s_by_output.samples, self._paths.d.samples
        elif kind == "reference":
            outputs = self._paths.reference_from_output.samples
            talkers = self._paths.reference_from_talker.samples
        else:
            outputs = self._paths.point_from_output.samples
            talkers = self._paths.point_from_talker.samples
        talker = talkers[row, self._talker] if self._talker is not None else None
        return outputs[row], talker

    def _speaker_gains(self) -> NDArray[np.float64]:
        return np.array(
            [
                _linear(self._dsp.gain_db(LevelPoint(LevelRole.SPEAKER_LEVEL, output)))
                for output in self._outputs
            ]
        )

    def _cabled(self, by_output: NDArray[np.float64]) -> NDArray[np.float64]:
        """Rows (…, outputs, taps) re-indexed by what each Tesira output really drives."""
        reached = [self._outputs.index(self._wiring.reaches(o)) for o in self._outputs]
        signs = np.array([self._wiring.sign(o) for o in self._outputs])
        return np.asarray(by_output[..., reached, :] * signs[:, None], dtype=np.float64)

    def _zone_paths(self, by_output: NDArray[np.float64]) -> NDArray[np.float64]:
        """Zone responses (…, zones, taps) through the loudspeaker levels and the cables."""
        cabled = self._cabled(by_output) * self._speaker_gains()[:, None]
        return np.stack([cabled[..., cols, :].sum(axis=-2) for cols in self._zone_outputs], -2)

    def voice_lift_settings(self) -> DspMatrixSettings:
        """G as the loop uses it: read back from the simulated DSP."""
        return self._dsp.matrix_settings()

    # --- one block of the measurement path ----------------------------------------------

    def _drive_block(self, stimulus: NDArray[np.float64], drive: _Drive) -> None:
        dsp, n_out = self._dsp, len(self._outputs)
        route: MeasurementRoute = dsp.route
        sent = stimulus * _linear(dsp.gain_db(_MEAS_MUTE))
        outputs = np.zeros((n_out, stimulus.size))
        talker = np.zeros(stimulus.size)
        if route.target is RouteTarget.ZONE and route.index is not None:
            for col in self._zone_outputs[route.index - 1]:
                outputs[col] = sent
        elif route.target is RouteTarget.OUTPUT and route.index is not None:
            outputs[self._outputs.index(route.index)] = sent
        elif route.target is RouteTarget.TALKER_SIMULATOR:
            talker = sent * _linear(dsp.gain_db(_TALKER_OUT))
        drive.outputs.append(outputs * self._speaker_gains()[:, None])
        drive.talker.append(talker)
        drive.stimulus.append(stimulus)
        drive.loopback_gain.append(_linear(dsp.gain_db(_LOOPBACK)))
        drive.mic_gain.append(_linear(dsp.gain_db(_MEAS_IN)))
        drive.master_open.append(1.0 if dsp.voice_lift_open else 0.0)

    def _loop(self) -> tuple[ClosedLoop, NDArray[np.float64] | None, int]:
        """Build the voice-lift loop from the DSP's state now.

        Returns the loop (G, and H through the loudspeaker levels and cables), the zones -> M23
        paths, and the common latency in samples.
        """
        h = ImpulseResponses[LobeId, ZoneId](
            samples=self._zone_paths(self._paths.h_by_output.samples),
            fs_hz=self._fs_hz,
            row_ids=self._lobe_ids,
            column_ids=tuple(zone.id for zone in self._room.zones),
        )
        settings = self.voice_lift_settings()
        mic_paths = self._mic_paths()
        to_mic = self._zone_paths(mic_paths[0]) if mic_paths is not None else None
        latency = round(settings.common_latency_ms * self._fs_hz / _MS_PER_S)
        loop = ClosedLoop(h, settings, zone_limit=FULL_SCALE)
        if loop.block_frames > self._block:
            loop = ClosedLoop(h, settings, block_frames=self._block, zone_limit=FULL_SCALE)
        return loop, to_mic, latency

    def _pace(self, start_s: float, index: int) -> None:
        if self.realtime:
            delay_s = start_s + index * self._block / self._fs_hz - time.monotonic()
            if delay_s > 0.0:
                time.sleep(delay_s)

    # --- AudioIO ------------------------------------------------------------------------

    def play_and_record(
        self,
        request: PlayRecordRequest,
        source: StimulusSource,
        *,
        cancel: CancelToken,
        progress: ProgressCallback,
    ) -> Recording:
        """Play ``source`` through the simulated bench and record the requested inputs.

        G, H, the loudspeaker levels in the loop and the M23 and talker places are taken when
        the call starts; the measurement path and ``CL_Master``'s mute are read per block.

        Raises:
            OperationCancelledError: If ``cancel`` was cancelled.
            InvalidPortValueError: If an input channel carries nothing on this bench, or the
                request's sample rate is not the virtual room's.
        """
        self._check_inputs(request.input_channels)
        if request.fs_hz != self._fs_hz:
            msg = f"request at {request.fs_hz:g} Hz, the virtual room runs at {self._fs_hz:g} Hz"
            raise InvalidPortValueError(msg)
        loop = self._loop() if self._has_crosspoints() else None
        routed = request.output_channel == self._layout.stimulus_output
        tail_blocks = math.ceil(request.tail_s * self._fs_hz / self._block)
        drive = _Drive()
        remaining_tail = tail_blocks
        start_s = time.monotonic()
        while True:
            cancel.raise_if_cancelled()
            self._pace(start_s, len(drive.stimulus))
            finished_before = source.finished
            block = np.asarray(source.next_block(self._block), dtype=np.float64)
            self._drive_block(block if routed else np.zeros(self._block), drive)
            if finished_before:
                if remaining_tail == 0:
                    break
                remaining_tail -= 1
        signals = self._acoustics(drive, loop)
        progress(Progress(1.0, "done"))
        columns = [signals[channel] for channel in request.input_channels]
        samples = np.clip(np.stack(columns, axis=1), -FULL_SCALE, FULL_SCALE)
        return Recording(samples=samples, fs_hz=self._fs_hz, input_channels=request.input_channels)

    def _check_inputs(self, channels: tuple[int, ...]) -> None:
        known = {
            self._layout.loopback_input,
            self._layout.mic_input,
            *self._layout.lobe_inputs.values(),
        }
        unknown = sorted(set(channels) - known)
        if unknown:
            msg = f"DVS inputs {unknown} carry nothing on this bench"
            raise InvalidPortValueError(msg)

    def _per_sample(self, gains: list[float]) -> NDArray[np.float64]:
        return np.repeat(np.asarray(gains, dtype=np.float64), self._block)

    def _has_crosspoints(self) -> bool:
        return bool(self.voice_lift_settings().crosspoints)

    def _acoustics(
        self, drive: _Drive, built: tuple[ClosedLoop, NDArray[np.float64] | None, int] | None
    ) -> dict[int, NDArray[np.float64]]:
        """Room, loop and noise for a whole call; returns each DVS input's signal."""
        n = len(drive.stimulus) * self._block
        stimulus = np.concatenate(drive.stimulus)
        outputs = np.concatenate(drive.outputs, axis=1)  # (outputs, n)
        talker = np.concatenate(drive.talker)
        driven = self._cabled_drive(outputs)

        lobes = self._lobe_noise.take(n).copy()
        h_by_output = self._paths.h_by_output.samples  # (lobes, outputs, taps)
        for col in range(driven.shape[0]):
            _convolve_into(lobes, driven[col], h_by_output[:, col])
        if self._talker is not None:
            _convolve_into(lobes, talker, self._paths.m.samples[:, self._talker])

        mic = self._mic_noise.take(n).copy()
        mic_paths = self._mic_paths()
        if mic_paths is not None:
            to_mic, from_talker = mic_paths
            for col in range(driven.shape[0]):
                _convolve_into(mic, driven[col], to_mic[col])
            if from_talker is not None:
                _convolve_into(mic, talker, from_talker)

        if built is not None and any(drive.master_open):
            loop, zone_to_mic, latency = built
            frames = math.ceil(n / loop.block_frames) * loop.block_frames
            excitation = np.zeros((frames, lobes.shape[0]))
            excitation[:n] = lobes.T
            per_block = np.repeat(np.asarray(drive.master_open), self._block // loop.block_frames)
            scale = np.ones(frames // loop.block_frames)
            scale[: per_block.size] = per_block
            closed, zones = loop.run_with_zones(excitation, block_scale=scale)
            lobes = closed[:n].T
            if zone_to_mic is not None:
                delayed = np.zeros((zones.shape[1], n))
                delayed[:, latency:] = zones[: max(n - latency, 0)].T
                for k in range(delayed.shape[0]):
                    _convolve_into(mic, delayed[k], zone_to_mic[k])

        signals = {self._layout.loopback_input: stimulus * self._per_sample(drive.loopback_gain)}
        signals[self._layout.mic_input] = mic[0] * self._per_sample(drive.mic_gain)
        for row, lobe in enumerate(self._lobe_ids):
            if lobe in self._layout.lobe_inputs:
                signals[self._layout.lobe_inputs[lobe]] = lobes[row]
        return signals

    def _cabled_drive(self, outputs: NDArray[np.float64]) -> NDArray[np.float64]:
        """Drive by Tesira output (outputs, n) -> drive by loudspeaker group it reaches."""
        driven = np.zeros_like(outputs)
        for col, output in enumerate(self._outputs):
            reached = self._outputs.index(self._wiring.reaches(output))
            driven[reached] += self._wiring.sign(output) * outputs[col]
        return driven

    def monitor(
        self, channels: tuple[int, ...], on_block: BlockCallback, *, cancel: CancelToken
    ) -> None:
        """Record ``channels`` block by block, with the loop running, until cancelled.

        Plays nothing. The loop is built from G, H and the loudspeaker levels the first time
        ``CL_Master`` is found unmuted, and kept for the rest of the call (later changes of G or
        of the levels are not seen); ``CL_Master``'s mute and ``CL_MeasIn`` are read per block.
        """
        self._check_inputs(channels)
        block = self._block
        built: tuple[ClosedLoop, NDArray[np.float64] | None, int] | None = None
        mic_tail = np.zeros(self._paths.h_by_output.samples.shape[-1] + block)
        start_s, index = time.monotonic(), 0
        while not cancel.is_cancelled:
            self._pace(start_s, index)
            index += 1
            lobes = self._lobe_noise.take(block)
            mic = self._mic_noise.take(block)[0]
            open_now = self._dsp.voice_lift_open
            if built is None and open_now and self._has_crosspoints():
                built = self._loop()
                loop, _, latency = built
                mic_tail = np.zeros(mic_tail.size + latency)
            if built is not None:
                loop, zone_to_mic, latency = built
                scale = np.full(block // loop.block_frames, 1.0 if open_now else 0.0)
                closed, zones = loop.run_with_zones(lobes.T, block_scale=scale)
                lobes = closed.T
                if zone_to_mic is not None:
                    for k in range(zones.shape[1]):
                        full = np.convolve(zones[:, k], zone_to_mic[k])
                        mic_tail[latency : latency + full.size] += full
            mic = mic + mic_tail[:block]
            mic_tail = np.concatenate([mic_tail[block:], np.zeros(block)])
            signals = {
                self._layout.loopback_input: np.zeros(block),
                self._layout.mic_input: mic * _linear(self._dsp.gain_db(_MEAS_IN)),
            }
            for row, lobe in enumerate(self._lobe_ids):
                if lobe in self._layout.lobe_inputs:
                    signals[self._layout.lobe_inputs[lobe]] = lobes[row]
            stacked = np.stack([signals[c] for c in channels], axis=1)
            on_block(np.clip(stacked, -FULL_SCALE, FULL_SCALE))
