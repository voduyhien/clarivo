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

_MASTER = LevelPoint(LevelRole.MASTER)
_MEAS_MUTE = LevelPoint(LevelRole.MEASUREMENT_MUTE)
_TALKER_OUT = LevelPoint(LevelRole.TALKER_OUTPUT)
_LOOPBACK = LevelPoint(LevelRole.LOOPBACK_REFERENCE)
_MEAS_IN = LevelPoint(LevelRole.MEASUREMENT_INPUT)


def _linear(level_db: float | None) -> float:
    return 0.0 if level_db is None else 10.0 ** (level_db / _AMPLITUDE_DB_FACTOR)


def pink_noise(n_samples: int, rng: np.random.Generator) -> NDArray[np.float64]:
    """Unit-RMS pink noise: white noise shaped by ``1/sqrt(f)`` in the frequency domain.

    Equal energy per octave (-3 dB per octave in a narrow-band spectrum); DC is removed.
    """
    spectrum = np.fft.rfft(rng.standard_normal(n_samples))
    bins = np.arange(spectrum.size, dtype=np.float64)
    bins[0] = np.inf
    noise = np.fft.irfft(spectrum / np.sqrt(bins), n=n_samples)
    return np.asarray(noise / np.sqrt(np.mean(noise**2)), dtype=np.float64)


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

        Raises:
            InvalidSimulationParameterError: On a bad block size or a wiring to a missing output.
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
        self._rng = np.random.default_rng(noise.seed if noise else 0)
        self._wiring = wiring
        self._layout = layout or DvsLayout.default_for(room)
        self._lobe_ids: tuple[LobeId, ...] = tuple(paths.h.row_ids)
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
        self._mic = ("seat", list(self._paths.s.row_ids).index(seat_id))

    def place_measurement_mic_at_point(self, point_id: MeasurementPointId) -> None:
        """Put the M23 at a measurement point."""
        self._mic = ("point", list(self._paths.point_from_output.row_ids).index(point_id))

    def place_talker_simulator(self, talker_id: TalkerPositionId) -> None:
        """Put the talker simulator at a talker position."""
        self._talker = list(self._paths.m.column_ids).index(talker_id)

    # --- paths --------------------------------------------------------------------------

    def _mic_paths(self) -> tuple[NDArray[np.float64], NDArray[np.float64] | None] | None:
        """IRs output -> M23 (outputs, taps) and talker -> M23 (taps), for the placed M23."""
        if self._mic is None:
            return None
        kind, row = self._mic
        if kind == "seat":
            outputs, talkers = self._paths.s_by_output.samples, self._paths.d.samples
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

    def _noise_rows(self, n_rows: int, n_frames: int) -> NDArray[np.float64]:
        if self._noise is None:
            return np.zeros((n_rows, n_frames))
        scale = 10.0 ** (self._noise.level_dbfs / _AMPLITUDE_DB_FACTOR)
        return np.stack([scale * pink_noise(n_frames, self._rng) for _ in range(n_rows)])

    def _loop(self, h_zone: NDArray[np.float64]) -> ClosedLoop:
        h = ImpulseResponses[LobeId, ZoneId](
            samples=h_zone,
            fs_hz=self._fs_hz,
            row_ids=self._lobe_ids,
            column_ids=tuple(zone.id for zone in self._room.zones),
        )
        settings = self.voice_lift_settings()
        loop = ClosedLoop(h, settings, zone_limit=FULL_SCALE)
        if loop.block_frames > self._block:
            loop = ClosedLoop(h, settings, block_frames=self._block, zone_limit=FULL_SCALE)
        return loop

    def _latency_samples(self) -> int:
        return round(self.voice_lift_settings().common_latency_ms * self._fs_hz / _MS_PER_S)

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

        Raises:
            OperationCancelledError: If ``cancel`` was cancelled.
            InvalidPortValueError: If an input channel carries nothing on this bench.
        """
        self._check_inputs(request.input_channels)
        routed = request.output_channel == self._layout.stimulus_output
        tail_blocks = math.ceil(request.tail_s * self._fs_hz / self._block)
        drive = _Drive()
        remaining_tail = tail_blocks
        while True:
            cancel.raise_if_cancelled()
            finished_before = source.finished
            block = np.asarray(source.next_block(self._block), dtype=np.float64)
            self._drive_block(block if routed else np.zeros(self._block), drive)
            if finished_before:
                if remaining_tail == 0:
                    break
                remaining_tail -= 1
        signals = self._acoustics(drive)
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

    def _acoustics(self, drive: _Drive) -> dict[int, NDArray[np.float64]]:
        """Room, loop and noise for a whole call; returns each DVS input's signal."""
        n = len(drive.stimulus) * self._block
        stimulus = np.concatenate(drive.stimulus)
        outputs = np.concatenate(drive.outputs, axis=1)  # (outputs, n)
        talker = np.concatenate(drive.talker)
        driven = self._cabled_drive(outputs)

        lobes = self._noise_rows(len(self._lobe_ids), n)
        h_by_output = self._paths.h_by_output.samples  # (lobes, outputs, taps)
        for col in range(driven.shape[0]):
            _convolve_into(lobes, driven[col], h_by_output[:, col])
        if self._talker is not None:
            _convolve_into(lobes, talker, self._paths.m.samples[:, self._talker])

        mic = self._noise_rows(1, n)
        mic_paths = self._mic_paths()
        if mic_paths is not None:
            to_mic, from_talker = mic_paths
            for col in range(driven.shape[0]):
                _convolve_into(mic, driven[col], to_mic[col])
            if from_talker is not None:
                _convolve_into(mic, talker, from_talker)

        if any(drive.master_open):
            loop = self._loop(self._zone_paths(h_by_output))
            frames = math.ceil(n / loop.block_frames) * loop.block_frames
            excitation = np.zeros((frames, lobes.shape[0]))
            excitation[:n] = lobes.T
            per_block = np.repeat(np.asarray(drive.master_open), self._block // loop.block_frames)
            scale = np.ones(frames // loop.block_frames)
            scale[: per_block.size] = per_block
            closed, zones = loop.run_with_zones(excitation, block_scale=scale)
            lobes = closed[:n].T
            if mic_paths is not None:
                zone_to_mic = self._zone_paths(mic_paths[0])
                latency = self._latency_samples()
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

        Plays nothing. The loop is built from G and H when the call starts; ``CL_Master``'s
        mute is read on every block.
        """
        self._check_inputs(channels)
        block = self._block
        n_lobes = len(self._lobe_ids)
        h_by_output = self._paths.h_by_output.samples
        loop = self._loop(self._zone_paths(h_by_output)) if self._dsp.voice_lift_open else None
        mic_paths = self._mic_paths()
        zone_to_mic = self._zone_paths(mic_paths[0]) if mic_paths is not None else None
        latency = self._latency_samples()
        taps = h_by_output.shape[-1]
        mic_tail = np.zeros(taps + latency + block)
        while not cancel.is_cancelled:
            lobes = self._noise_rows(n_lobes, block)
            mic = self._noise_rows(1, block)[0]
            if loop is not None:
                scale = np.full(
                    block // loop.block_frames, 1.0 if self._dsp.voice_lift_open else 0.0
                )
                closed, zones = loop.run_with_zones(lobes.T, block_scale=scale)
                lobes = closed.T
                if zone_to_mic is not None:
                    contribution = np.zeros(mic_tail.size)
                    for k in range(zones.shape[1]):
                        full = np.convolve(zones[:, k], zone_to_mic[k])
                        contribution[latency : latency + full.size] += full
                    mic_tail += contribution
            if mic_paths is not None:
                mic = mic + mic_tail[:block]
            mic_tail = np.concatenate([mic_tail[block:], np.zeros(block)])
            signals = {
                self._layout.loopback_input: np.zeros(block),
                self._layout.mic_input: mic * _linear(self._dsp.gain_db(_MEAS_IN)),
            }
            for row, lobe in enumerate(self._lobe_ids):
                if lobe in self._layout.lobe_inputs:
                    signals[self._layout.lobe_inputs[lobe]] = lobes[row]
            on_block(np.clip(np.stack([signals[c] for c in channels], axis=1), -1.0, 1.0))
