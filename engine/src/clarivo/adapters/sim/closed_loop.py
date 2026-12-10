"""The voice-lift loop simulated in the time domain: lobes -> G -> zones -> H -> lobes (task 2.4).

A ring-out needs a loop that really closes. The paths are the virtual room's H (FIR) and a G built
from ``DspMatrixSettings`` exactly as ``model.dsp_matrix.lobe_to_zone`` defines it, so the
simulated ring-out threshold must equal the phase-aware prediction
(``model.ringout.nyquist_ring_threshold``) up to the frequency grid and the detection: a
self-check of the whole chain (ADR-0007, rewritten from the Phase 1 spike ``loop_sim.py``).

- The common latency (Dante + Tesira, inside G) is the same for every crosspoint, so it commutes
  with G and is moved into H. Each block of lobe samples then depends only on zone samples at
  least one block old, provided the shortest loop delay is at least one block, and the loop is
  computed exactly, block by block.
- H is convolved by uniformly partitioned overlap-save (W. G. Gardner, "Efficient convolution
  without input-output delay", JAES 43(3), 1995): one FFT per zone and one inverse FFT per lobe
  each block.
- Crosspoint and common delays must be whole samples, so the prediction's G is exact.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.adapters.sim.errors import InvalidSimulationParameterError
from clarivo.adapters.sim.virtual_room import ImpulseResponses
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.model.dsp_matrix import DspMatrixSettings

_MS_PER_S: Final = 1_000.0
_AMPLITUDE_DB_FACTOR: Final = 20.0
# A delay in ms must land on a sample to within this (rounding of ms values).
_WHOLE_SAMPLE_TOLERANCE: Final = 1e-6
# Largest block used: 512 samples (10.7 ms at 48 kHz); smaller if the shortest loop is shorter.
MAX_BLOCK_FRAMES: Final = 512
MIN_BLOCK_FRAMES: Final = 16

# Ring detection: a white-noise burst excites the loop, then it runs on its own. The loop rings
# if the energy in a later window is larger than in an earlier one (a growing pole). Windows at
# 2 s and 3 s: a strong mode that is still dying out can mask a weak growing one for a while.
# With lobes that widen at low frequency, a 1 s / 2 s pair put one room 0.28 dB too high; 2 s /
# 3 s gives the exact threshold there and later windows change nothing (task 2.4).
BURST_S: Final = 0.1
FIRST_WINDOW_S: Final = 2.0
SECOND_WINDOW_S: Final = 3.0
WINDOW_S: Final = 0.25
# Stop early once the lobes are this far above the burst: the loop clearly rings.
_RUNAWAY_FACTOR: Final = 1e6


def _whole_samples(delay_ms: float, fs_hz: float, what: str) -> int:
    samples = delay_ms * fs_hz / _MS_PER_S
    if abs(samples - round(samples)) > _WHOLE_SAMPLE_TOLERANCE:
        msg = f"{what} {delay_ms} ms is not a whole number of samples at {fs_hz:g} Hz"
        raise InvalidSimulationParameterError(msg)
    return round(samples)


class ClosedLoop:
    """The closed loop; state is kept from one ``run`` to the next."""

    def __init__(
        self,
        h: ImpulseResponses[LobeId, ZoneId],
        settings: DspMatrixSettings,
        *,
        block_frames: int | None = None,
        zone_limit: float | None = None,
    ) -> None:
        """Build the loop.

        Args:
            h: Zone -> lobe responses (rows lobes, columns zones), without the Tesira latency.
            settings: G; its crosspoints name zones and lobes of ``h``.
            block_frames: Samples per block; default the largest power of two not longer than
                the shortest loop delay (at most ``MAX_BLOCK_FRAMES``).
            zone_limit: Clip each zone signal to ``±zone_limit`` (FS): the output converter of
                a real DSP at full scale. ``None`` keeps the loop linear (ring-out analysis).

        Raises:
            InvalidSimulationParameterError: If a delay is not a whole sample, a crosspoint
                names an unknown zone or lobe, or the shortest loop is shorter than one block.
        """
        fs = h.fs_hz
        self._lobes = h.row_ids
        self._zones = h.column_ids
        latency = _whole_samples(settings.common_latency_ms, fs, "common latency")
        n_l, n_z = len(self._lobes), len(self._zones)
        self._gains = np.zeros((n_z, n_l))
        self._delays = np.zeros((n_z, n_l), dtype=np.int64)
        unknown = (set(settings.input_gain_db) - set(self._lobes)) | (
            set(settings.zone_level_db) - set(self._zones)
        )
        if unknown:
            msg = f"settings name zones or lobes not in H: {sorted(map(str, unknown))}"
            raise InvalidSimulationParameterError(msg)
        for (zone, lobe), crosspoint in settings.crosspoints.items():
            if zone not in self._zones or lobe not in self._lobes:
                msg = f"crosspoint ({zone}, {lobe}) names a zone or lobe not in H"
                raise InvalidSimulationParameterError(msg)
            z, k = self._zones.index(zone), self._lobes.index(lobe)
            level_db = (
                settings.input_gain_db.get(lobe, 0.0)
                + crosspoint.level_db
                + settings.master_db
                + settings.zone_level_db.get(zone, 0.0)
            )
            self._gains[z, k] = 10.0 ** (level_db / _AMPLITUDE_DB_FACTOR)
            self._delays[z, k] = _whole_samples(crosspoint.delay_ms, fs, "crosspoint delay")

        delayed = np.concatenate([np.zeros((n_l, n_z, latency)), h.samples], axis=-1)
        nonzero = np.flatnonzero(np.any(delayed != 0.0, axis=(0, 1)))
        first = int(nonzero[0]) if nonzero.size else delayed.shape[-1]
        shortest = first + (int(self._delays[self._gains != 0].min()) if np.any(self._gains) else 0)
        if block_frames is None:
            block_frames = min(MAX_BLOCK_FRAMES, 2 ** int(math.log2(max(first, 1))))
        if block_frames < MIN_BLOCK_FRAMES or first < block_frames:
            msg = (
                f"the shortest path through H plus the latency is {first} samples, under one "
                f"block ({block_frames}); the loop cannot be computed block by block"
            )
            raise InvalidSimulationParameterError(msg)
        if zone_limit is not None and not (math.isfinite(zone_limit) and zone_limit > 0.0):
            msg = f"zone_limit must be positive, got {zone_limit!r}"
            raise InvalidSimulationParameterError(msg)
        self._zone_limit = zone_limit
        self.shortest_loop_samples = shortest
        self.block_frames = block_frames
        self.fs_hz = fs

        block = block_frames
        n_parts = math.ceil(delayed.shape[-1] / block)
        padded = np.zeros((n_l, n_z, n_parts * block))
        padded[..., : delayed.shape[-1]] = delayed
        parts = padded.reshape(n_l, n_z, n_parts, block)
        spectra = np.fft.rfft(np.concatenate([parts, np.zeros_like(parts)], axis=-1), axis=-1)
        # Partition 0 is zero (checked above); partition p multiplies the zone frame p blocks old.
        self._parts = np.moveaxis(spectra[:, :, 1:], 2, 0)  # (parts - 1, lobes, zones, bins)
        self._history = np.zeros((n_parts - 1, n_z, block + 1), dtype=np.complex128)
        self._previous_zone = np.zeros((n_z, block))
        longest = int(self._delays.max()) + block
        self._lobe_memory = np.zeros((n_l, longest))

    @property
    def lobe_ids(self) -> tuple[LobeId, ...]:
        """Lobes, in the order of the columns of ``run``."""
        return self._lobes

    def run(self, excitation: NDArray[np.float64]) -> NDArray[np.float64]:
        """Run whole blocks; ``excitation`` (frames, lobes) is added at the lobes.

        Returns:
            The lobe signals, shape ``(frames, lobes)``.

        Raises:
            InvalidSimulationParameterError: If the frame count is not a whole number of blocks.
        """
        lobes, _ = self.run_with_zones(excitation)
        return lobes

    def run_with_zones(
        self,
        excitation: NDArray[np.float64],
        *,
        block_scale: NDArray[np.float64] | None = None,
    ) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """Run whole blocks and return the lobe signals and the zone signals G sends out.

        Args:
            excitation: Added at the lobes, shape ``(frames, lobes)``.
            block_scale: One gain per block applied to every zone signal (``CL_Master``'s mute
                taking effect mid-run); 1 everywhere by default.

        Returns:
            Lobes ``(frames, lobes)`` and zones ``(frames, zones)``; a zone signal is what
            ``CL_ZoneSum`` emits, before the common latency.

        Raises:
            InvalidSimulationParameterError: If the frame count is not a whole number of blocks
                or ``block_scale`` has the wrong length.
        """
        block = self.block_frames
        if excitation.ndim != 2 or excitation.shape[1] != len(self._lobes):  # noqa: PLR2004
            msg = f"excitation must be (frames, {len(self._lobes)}), got {excitation.shape}"
            raise InvalidSimulationParameterError(msg)
        if excitation.shape[0] % block:
            msg = f"run whole blocks of {block} frames, got {excitation.shape[0]}"
            raise InvalidSimulationParameterError(msg)
        n_blocks = excitation.shape[0] // block
        if block_scale is None:
            block_scale = np.ones(n_blocks)
        if block_scale.shape != (n_blocks,):
            msg = f"block_scale must have {n_blocks} values, got shape {block_scale.shape}"
            raise InvalidSimulationParameterError(msg)
        lobes = np.empty_like(excitation, dtype=np.float64)
        zones = np.empty((excitation.shape[0], len(self._zones)))
        for b in range(n_blocks):
            rows = slice(b * block, (b + 1) * block)
            lobe, zone = self._step(excitation[rows].T, float(block_scale[b]))
            lobes[rows], zones[rows] = lobe.T, zone.T
        return lobes, zones

    def _step(
        self, excitation: NDArray[np.float64], scale: float
    ) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        block = self.block_frames
        spectrum = np.einsum("plzf,pzf->lf", self._parts, self._history)
        lobes = np.fft.irfft(spectrum, n=2 * block, axis=-1)[:, block:] + excitation
        memory = np.concatenate([self._lobe_memory, lobes], axis=1)[
            :, -self._lobe_memory.shape[1] :
        ]
        self._lobe_memory = memory
        end = memory.shape[1]
        zone = np.zeros((len(self._zones), block))
        for z, k in zip(*np.nonzero(self._gains), strict=True):
            d = int(self._delays[z, k])
            zone[z] += self._gains[z, k] * memory[k, end - block - d : end - d]
        zone *= scale
        if self._zone_limit is not None:
            np.clip(zone, -self._zone_limit, self._zone_limit, out=zone)
        frame = np.concatenate([self._previous_zone, zone], axis=1)
        self._previous_zone = zone
        if self._history.shape[0]:
            self._history = np.roll(self._history, 1, axis=0)
            self._history[0] = np.fft.rfft(frame, axis=-1)
        return np.asarray(lobes, dtype=np.float64), zone


def rings(
    h: ImpulseResponses[LobeId, ZoneId], settings: DspMatrixSettings, *, seed: int = 0
) -> bool:
    """Whether the loop rings: its energy still grows a second after a noise burst.

    Args:
        h: Zone -> lobe responses.
        settings: G, with the ``master_db`` to try.
        seed: Seed of the burst.
    """
    loop = ClosedLoop(h, settings)
    block = loop.block_frames
    fs = loop.fs_hz
    rng = np.random.default_rng(seed)
    n_lobes = len(loop.lobe_ids)

    def blocks(duration_s: float) -> int:
        return max(1, round(duration_s * fs / block))

    burst = rng.standard_normal((blocks(BURST_S) * block, n_lobes))
    burst_rms = float(np.sqrt(np.mean(burst**2)))
    loop.run(burst)
    elapsed_blocks = blocks(BURST_S)
    energies = []
    for window_start_s in (FIRST_WINDOW_S, SECOND_WINDOW_S):
        gap = blocks(window_start_s) - elapsed_blocks
        for _ in range(max(gap, 0)):
            quiet = loop.run(np.zeros((block, n_lobes)))
            if float(np.sqrt(np.mean(quiet**2))) > _RUNAWAY_FACTOR * burst_rms:
                return True
        window = loop.run(np.zeros((blocks(WINDOW_S) * block, n_lobes)))
        elapsed_blocks = blocks(window_start_s) + blocks(WINDOW_S)
        energies.append(float(np.sum(window**2)))
    return energies[1] > energies[0]


def simulated_ring_threshold_db(
    h: ImpulseResponses[LobeId, ZoneId],
    settings: DspMatrixSettings,
    *,
    low_db: float,
    high_db: float,
    tolerance_db: float = 0.05,
    seed: int = 0,
    ring_test: Callable[..., bool] = rings,
) -> float:
    """CL_Master at which the simulated loop starts to ring, by bisection.

    Args:
        h: Zone -> lobe responses.
        settings: G; its ``master_db`` is replaced by the levels tried.
        low_db: A level where the loop is stable.
        high_db: A level where it rings.
        tolerance_db: Width of the final bracket.
        seed: Seed of the bursts.
        ring_test: The ring test (injectable for tests).

    Returns:
        The middle of the final bracket.

    Raises:
        InvalidSimulationParameterError: If ``low_db`` rings or ``high_db`` does not.
    """

    def at(master_db: float) -> bool:
        return bool(ring_test(h, dataclasses.replace(settings, master_db=master_db), seed=seed))

    if at(low_db) or not at(high_db):
        msg = f"[{low_db}, {high_db}] dB does not bracket the ring-out threshold"
        raise InvalidSimulationParameterError(msg)
    while high_db - low_db > tolerance_db:
        middle = (low_db + high_db) / 2.0
        if at(middle):
            high_db = middle
        else:
            low_db = middle
    return (low_db + high_db) / 2.0
