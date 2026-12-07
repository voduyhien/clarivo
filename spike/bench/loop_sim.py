"""A simulated voice-lift loop (MXA920 lobes -> Tesira G -> zones -> room -> lobes), block by block.

The ring-out (task 1.5) needs a loop that really closes, so the detector and the procedure can
be tried without hardware. Every path is a known FIR, the same one the prediction uses, so the
simulated ring-out threshold must equal the phase-aware prediction (``nyquist_ring_threshold``)
up to the detector's bias: a self-check of the whole chain.

- Room: the zone -> lobe and zone -> M23 impulse responses of ``SimulatedBench`` (direct sound
  4-13 ms plus a decaying tail), truncated to ``ir_length_s`` and delayed by the common latency
  (Dante + Tesira processing, which belongs to G but commutes with it). White room noise of a
  known RMS is added at every microphone.
- G: ``10^((level + master) / 20)`` per active crosspoint with its delay, in whole samples. A
  crosspoint delay must be a whole number of samples, so the prediction's G is exact.
- Each block of lobe samples depends only on zone samples at least one block old, because the
  shortest loop delay (common latency + direct sound - the sinc half-width) is at least one
  block; then the loop is computed exactly, block by block. The room is convolved by uniformly
  partitioned overlap-save (W. G. Gardner, "Efficient convolution without input-output delay",
  JAES 43(3), 1995): one FFT per zone and one inverse FFT per microphone each block.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Final

import numpy as np
import scipy.signal
from numpy.typing import NDArray

from bench.config import BenchConfig
from bench.simulate import SimulatedBench

M23_NAME: Final = "M23"
# Room noise at every microphone: -60 dBFS RMS, white (the detector's tests use the same).
LOOP_NOISE_RMS: Final = 1e-3
# Room IRs are cut here: RT60 0.5 s decays by 30 dB in 0.25 s; the prediction uses the same cut.
LOOP_IR_LENGTH_S: Final = 0.25
# 5.3 ms at 48 kHz: the largest power of two under the shortest simulated loop (6 ms latency +
# 4 ms direct sound - 1.3 ms sinc half-width = 418 samples), so the block-wise loop is exact.
LOOP_BLOCK_FRAMES: Final = 256
# Band of the simulated loudspeaker -> microphone chain: 4th-order Butterworth band-pass applied
# to every room IR, as real speakers and the MXA920 limit the loop's band; without it the loop
# could ring anywhere up to fs/2, outside any prediction band.
SIM_CHAIN_BAND_HZ: Final = (100.0, 8_000.0)
_SIM_CHAIN_ORDER: Final = 4
# room_response: frequencies evaluated together by the direct transform (256 x 12 000 taps x
# 16 bytes = 49 MB), and how close to a whole bin a grid frequency must be for the rfft path.
_DFT_CHUNK_FREQS: Final = 256
_BIN_TOLERANCE: Final = 1e-6
_MS_PER_S: Final = 1e3
_DB_PER_AMPLITUDE_DECADE: Final = 20.0
# A delay in ms must land on a sample to within this (rounding of ms values written in TOML).
_WHOLE_SAMPLE_TOLERANCE: Final = 1e-6


class LoopSimulationError(ValueError):
    """The simulated loop cannot be built as asked."""


def _whole_samples(delay_ms: float, fs_hz: float, what: str) -> int:
    samples = delay_ms * fs_hz / _MS_PER_S
    if abs(samples - round(samples)) > _WHOLE_SAMPLE_TOLERANCE:
        msg = f"{what} {delay_ms} ms is not a whole number of samples at {fs_hz:g} Hz"
        raise LoopSimulationError(msg)
    return round(samples)


class SimulatedLoop:
    """A closed voice-lift loop; the ring-out's ``RingoutRig`` in simulation.

    Microphone channels are the lobes in order, then the M23.
    """

    def __init__(
        self,
        irs: Mapping[tuple[str, str], NDArray[np.float64]],
        *,
        lobes: Sequence[str],
        zones: Sequence[str],
        fs_hz: float,
        common_latency_ms: float,
        seed: int = 0,
        block_frames: int = LOOP_BLOCK_FRAMES,
        gain_error_db: float = 0.0,
    ) -> None:
        """Build the loop, every crosspoint off and CL_Master muted.

        Args:
            irs: Room IR per ``(microphone, zone)``, for every lobe and the M23; equal lengths.
            lobes: Lobe names, in channel order.
            zones: Zone names.
            fs_hz: Sample rate.
            common_latency_ms: Dante + Tesira latency inside G, a whole number of samples.
            seed: Room-noise seed.
            block_frames: Samples per simulated block.
            gain_error_db: Error of the real loop gain against the model, applied to every
                crosspoint (0 for the self-check; non-zero to try a wrong prediction).

        Raises:
            LoopSimulationError: If an IR is missing, the latency is not a whole number of
                samples, or the shortest loop delay is shorter than one block.
        """
        self._lobes = tuple(lobes)
        self._zones = tuple(zones)
        self._fs_hz = fs_hz
        self._block = block_frames
        self._gain_error = 10 ** (gain_error_db / _DB_PER_AMPLITUDE_DECADE)
        microphones = (*self._lobes, M23_NAME)
        missing = [(m, z) for m in microphones for z in self._zones if (m, z) not in irs]
        if missing:
            msg = f"missing room IRs for {missing}"
            raise LoopSimulationError(msg)
        latency = _whole_samples(common_latency_ms, fs_hz, "common latency")
        n_ir = {irs[(m, z)].size for m in microphones for z in self._zones}
        if len(n_ir) != 1:
            msg = "room IRs must all have the same length"
            raise LoopSimulationError(msg)
        self._room = np.stack(
            [np.stack([irs[(m, z)] for z in self._zones]) for m in microphones]
        )  # (microphones, zones, taps), without the latency
        delayed = np.concatenate([np.zeros((*self._room.shape[:2], latency)), self._room], axis=-1)
        first = int(np.flatnonzero(np.any(delayed != 0.0, axis=(0, 1)))[0])
        if first < block_frames:
            msg = (
                f"shortest loop delay {first} samples is under one block ({block_frames}); "
                "raise the common latency or shorten the block"
            )
            raise LoopSimulationError(msg)
        n_parts = math.ceil(delayed.shape[-1] / block_frames)
        padded = np.zeros((*delayed.shape[:2], n_parts * block_frames))
        padded[..., : delayed.shape[-1]] = delayed
        parts = padded.reshape(*delayed.shape[:2], n_parts, block_frames)
        spectra = np.fft.rfft(
            np.concatenate([parts, np.zeros_like(parts)], axis=-1), axis=-1
        )  # (microphones, zones, parts, bins)
        # Partition 0 is zero (checked above); the others multiply past zone blocks.
        self._parts = np.moveaxis(spectra[:, :, 1:], 2, 0)  # (parts - 1, microphones, zones, bins)
        self._history = np.zeros(
            (n_parts - 1, len(self._zones), block_frames + 1), dtype=np.complex128
        )
        self._previous_zone = np.zeros((len(self._zones), block_frames))
        self._gains = np.zeros((len(self._zones), len(self._lobes)))
        self._delays = np.zeros((len(self._zones), len(self._lobes)), dtype=np.int64)
        self._lobe_memory = np.zeros((len(self._lobes), block_frames))
        self._master: float | None = None
        self._rng = np.random.default_rng(seed)
        self._pending = np.zeros((0, len(microphones)))
        self.master_history: list[float | None] = []
        self.frames = 0

    @classmethod
    def from_config(
        cls,
        config: BenchConfig,
        *,
        common_latency_ms: float,
        seed: int = 0,
        gain_error_db: float = 0.0,
    ) -> SimulatedLoop:
        """The loop of the simulated bench: its zone -> lobe and zone -> M23 paths."""
        bench = SimulatedBench(config)
        n_ir = round(LOOP_IR_LENGTH_S * config.fs_hz)
        lobes = tuple(lobe.name for lobe in config.lobes)
        sos = scipy.signal.butter(
            _SIM_CHAIN_ORDER, SIM_CHAIN_BAND_HZ, btype="bandpass", fs=config.fs_hz, output="sos"
        )
        irs = {
            (m, z): scipy.signal.sosfilt(sos, bench.acoustic_ir(z, m))[:n_ir]
            for m in (*lobes, M23_NAME)
            for z in config.zones
        }
        return cls(
            irs,
            lobes=lobes,
            zones=config.zones,
            fs_hz=config.fs_hz,
            common_latency_ms=common_latency_ms,
            seed=seed,
            gain_error_db=gain_error_db,
        )

    @property
    def microphones(self) -> tuple[str, ...]:
        """Recorded channel names: the lobes, then the M23."""
        return (*self._lobes, M23_NAME)

    @property
    def fs_hz(self) -> float:
        """Sample rate."""
        return self._fs_hz

    def room_response(self, freqs_hz: NDArray[np.float64]) -> NDArray[np.complex128]:
        """H(f) zone -> lobe, shape ``(freqs, lobes, zones)``, of the room paths (no latency).

        On a uniform grid starting at a multiple of its step (the prediction grid) this is one
        zero-padded rfft; any other frequencies are evaluated directly, a chunk at a time, so
        memory stays at ``_DFT_CHUNK_FREQS`` x taps.
        """
        lobes = self._room[: len(self._lobes)]
        freqs = np.asarray(freqs_hz, dtype=np.float64)
        if freqs.size > 1:
            step = float(freqs[1] - freqs[0])
            n_fft = round(self._fs_hz / step) if step > 0.0 else 0
            bins = freqs * n_fft / self._fs_hz
            if (
                n_fft >= lobes.shape[-1]
                and np.allclose(bins, np.round(bins), rtol=0.0, atol=_BIN_TOLERANCE)
                and np.allclose(np.diff(freqs), step)
            ):
                spectrum = np.fft.rfft(lobes, n=n_fft, axis=-1)[..., np.round(bins).astype(int)]
                return np.moveaxis(spectrum, -1, 0)
        t = np.arange(lobes.shape[-1]) / self._fs_hz
        response = np.empty((freqs.size, *lobes.shape[:2]), dtype=np.complex128)
        for start in range(0, freqs.size, _DFT_CHUNK_FREQS):
            chunk = freqs[start : start + _DFT_CHUNK_FREQS]
            kernel = np.exp(-2j * np.pi * chunk[:, None] * t[None, :])  # rfft convention
            response[start : start + chunk.size] = np.einsum("lzt,ft->flz", lobes, kernel)
        return response

    def apply_crosspoints(self, crosspoints: Mapping[tuple[str, str], tuple[float, float]]) -> None:
        """Set G at CL_Master = 0 dB: ``(zone, lobe) -> (level_db, delay_ms)``; others off.

        Raises:
            LoopSimulationError: If a name is unknown or a delay is not a whole sample.
        """
        gains = np.zeros_like(self._gains)
        delays = np.zeros_like(self._delays)
        for (zone, lobe), (level_db, delay_ms) in crosspoints.items():
            if zone not in self._zones or lobe not in self._lobes:
                msg = f"unknown crosspoint ({zone}, {lobe})"
                raise LoopSimulationError(msg)
            z, k = self._zones.index(zone), self._lobes.index(lobe)
            gains[z, k] = 10 ** (level_db / _DB_PER_AMPLITUDE_DECADE)
            delays[z, k] = _whole_samples(delay_ms, self._fs_hz, "crosspoint delay")
        self._gains = gains * self._gain_error
        self._delays = delays
        longest = int(delays.max()) + self._block
        if self._lobe_memory.shape[1] < longest:
            grown = np.zeros((len(self._lobes), longest))
            grown[:, -self._lobe_memory.shape[1] :] = self._lobe_memory
            self._lobe_memory = grown

    def set_master_db(self, master_db: float) -> None:
        """Set CL_Master (unmuted)."""
        self._master = master_db
        self.master_history.append(master_db)

    def mute_master(self) -> None:
        """Mute CL_Master: the loop opens at the next block."""
        self._master = None
        self.master_history.append(None)

    def record(self, n_frames: int) -> NDArray[np.float64]:
        """Run the loop for ``n_frames`` and return the microphones, ``(n_frames, channels)``."""
        while self._pending.shape[0] < n_frames:
            self._pending = np.concatenate([self._pending, self._step()])
        out, self._pending = self._pending[:n_frames], self._pending[n_frames:]
        self.frames += n_frames
        return out

    def _step(self) -> NDArray[np.float64]:
        """One block: microphones from past zone blocks, then this block's zone signals."""
        block = self._block
        spectrum = np.einsum("pmzf,pzf->mf", self._parts, self._history)
        mics = np.fft.irfft(spectrum, n=2 * block, axis=-1)[:, block:]
        mics += self._rng.normal(0.0, LOOP_NOISE_RMS, mics.shape)
        lobes = mics[: len(self._lobes)]
        memory = np.concatenate([self._lobe_memory, lobes], axis=1)[
            :, -self._lobe_memory.shape[1] :
        ]
        self._lobe_memory = memory
        zone = np.zeros((len(self._zones), block))
        if self._master is not None:
            master = 10 ** (self._master / _DB_PER_AMPLITUDE_DECADE)
            end = memory.shape[1]
            for z, k in zip(*np.nonzero(self._gains), strict=True):
                d = int(self._delays[z, k])
                zone[z] += master * self._gains[z, k] * memory[k, end - block - d : end - d]
        frame = np.concatenate([self._previous_zone, zone], axis=1)
        self._previous_zone = zone
        if self._history.shape[0]:
            self._history = np.roll(self._history, 1, axis=0)
            self._history[0] = np.fft.rfft(frame, axis=-1)
        return mics.T
