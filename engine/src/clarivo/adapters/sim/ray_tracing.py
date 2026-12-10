"""Stochastic ray tracing for the late, scattered part of the virtual room's responses (task 2.4).

The image-source model covers the purely specular paths up to a low order. Everything else, the
paths with at least one scattered reflection and the specular paths of higher order, comes from
rays (M. Vorländer, "Auralization", 2nd ed., Springer 2020, §11.2; the split avoids counting a
path twice, as in hybrid models):

- ``n_rays`` rays leave the source in uniformly random directions, each carrying an energy per
  octave band weighted by the source's directivity (power gain ``g²``) and ``4π / n_rays``;
- at a wall a ray loses the fraction ``alpha`` of its energy per band; with probability
  ``s`` (scattering coefficient) it leaves in a Lambert (cosine) direction, else
  specularly; air absorbs ``e^(-m·d)`` along the way;
- a receiver is a sphere of radius ``RECEIVER_RADIUS_M``; a ray crossing it adds
  ``E · L / V`` to the energy-time histogram (``L`` the chord, ``V`` the sphere's volume inside
  the room), which
  for a free field gives the energy density ``1 / d²`` of the image-source normalisation;
- the histogram is turned into an impulse response by scaling one white Gaussian sequence
  per band to each bin's energy, filtering it into that band and adding the bands.

Random numbers come from ``numpy.random.default_rng`` seeded per source and receiver, so a
simulation is reproducible.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Protocol

import numpy as np
from numpy.typing import NDArray

from clarivo.adapters.sim.directivity import DirectivityPattern

# Receiver sphere radius: 0.5 m, the pyroomacoustics default; small enough for room-scale
# positions, large enough that a few thousand rays give a smooth late histogram.
RECEIVER_RADIUS_M: Final = 0.5
# Width of an energy-time histogram bin: 48 samples at 48 kHz, short against any decay.
HISTOGRAM_BIN_S: Final = 1.0e-3
# A ray is dropped once its energy has fallen this far below its start in every band.
_MIN_RELATIVE_ENERGY: Final = 1.0e-9
_FULL_SPHERE_SR: Final = 4.0 * math.pi
_AXES: Final = 3
# Pick a helper axis not parallel to the normal when building a tangent frame.
_PARALLEL_LIMIT: Final = 0.9


class BandSplitter(Protocol):
    """An octave filter bank (pyroomacoustics ``OctaveBandsFactory``)."""

    def analysis(self, x: NDArray[np.float64], band: int) -> NDArray[np.float64]:
        """Return ``x`` filtered into one band."""
        ...


@dataclass(frozen=True, slots=True, eq=False)
class TraceBox:
    """The box in local coordinates and its walls' absorption per band.

    Attributes:
        size_m: ``[width, depth, height]``.
        absorption: Shape ``(3, 2, n_bands)``: axis, low/high wall, band.
        scattering: Scattering coefficient of every wall, in [0, 1].
        air_per_m: Air energy attenuation per metre, per band.
        band_centers_hz: Centre of each band, where the directivity is evaluated.
        speed_m_s: Speed of sound.
    """

    size_m: NDArray[np.float64]
    absorption: NDArray[np.float64]
    scattering: float
    air_per_m: NDArray[np.float64]
    speed_m_s: float
    band_centers_hz: NDArray[np.float64]


@dataclass(frozen=True, slots=True, eq=False)
class TraceReceiver:
    """A receiver sphere: centre (local coordinates), aim and directivity."""

    position_m: NDArray[np.float64]
    aim: NDArray[np.float64]
    pattern: DirectivityPattern


# Grid points per axis used to measure the part of a receiver sphere inside the room:
# 48³ points over the sphere's cube put the volume within 0.5 % (checked against caps).
_VOLUME_GRID_POINTS: Final = 48


def inside_volume_m3(centre_m: NDArray[np.float64], size_m: NDArray[np.float64]) -> float:
    """Volume of the receiver sphere at ``centre_m`` that lies inside the box (review B3).

    A device near a surface (0.1 m below the ceiling) has part of its sphere outside the room,
    where no ray can pass; dividing by the full volume would understate its energy.
    """
    r = RECEIVER_RADIUS_M
    axis = (np.arange(_VOLUME_GRID_POINTS) + 0.5) / _VOLUME_GRID_POINTS * 2 * r - r
    grid = np.stack(np.meshgrid(axis, axis, axis, indexing="ij"), axis=-1).reshape(-1, _AXES)
    in_sphere = np.einsum("ij,ij->i", grid, grid) <= r**2
    points = centre_m + grid[in_sphere]
    inside = np.all((points >= 0.0) & (points <= size_m), axis=1)
    cell = (2 * r / _VOLUME_GRID_POINTS) ** 3
    return float(np.count_nonzero(inside) * cell)


def _random_directions(rng: np.random.Generator, n: int) -> NDArray[np.float64]:
    v = rng.standard_normal((n, _AXES))
    return np.asarray(v / np.linalg.norm(v, axis=1, keepdims=True), dtype=np.float64)


def _lambert(rng: np.random.Generator, normals: NDArray[np.float64]) -> NDArray[np.float64]:
    """Cosine-distributed directions about the given unit normals (Malley's method)."""
    n = normals.shape[0]
    r = np.sqrt(rng.random(n))
    phi = 2.0 * np.pi * rng.random(n)
    local = np.stack([r * np.cos(phi), r * np.sin(phi), np.sqrt(1.0 - r**2)], axis=1)
    x_axis, y_axis = [[1.0, 0.0, 0.0]], [[0.0, 1.0, 0.0]]
    helper = np.where(np.abs(normals[:, :1]) < _PARALLEL_LIMIT, x_axis, y_axis)
    t1 = np.cross(normals, helper)
    t1 /= np.linalg.norm(t1, axis=1, keepdims=True)
    t2 = np.cross(normals, t1)
    out = local[:, :1] * t1 + local[:, 1:2] * t2 + local[:, 2:] * normals
    return np.asarray(out, dtype=np.float64)


def energy_histograms(  # noqa: PLR0915 - one tracing loop, kept whole
    box: TraceBox,
    source_m: NDArray[np.float64],
    source_aim: NDArray[np.float64],
    source_pattern: DirectivityPattern,
    receivers: Sequence[TraceReceiver],
    *,
    n_rays: int,
    length_s: float,
    count_from_order: int,
    seed: int,
) -> NDArray[np.float64]:
    """Energy-time histograms of one source at several receivers.

    Args:
        box: Room and wall properties.
        source_m: Source position (local coordinates).
        source_aim: Source aim, unit vector.
        source_pattern: Source directivity.
        receivers: Receiver spheres.
        n_rays: Number of rays.
        length_s: Histogram length.
        count_from_order: A ray that has only been reflected specularly counts once it has had
            at least this many reflections (lower orders are left to the image sources); a
            scattered ray always counts.
        seed: Random seed.

    Returns:
        Shape ``(n_receivers, n_bands, n_bins)``: energy per ``HISTOGRAM_BIN_S`` bin.
    """
    rng = np.random.default_rng(seed)
    n_bands = box.air_per_m.size
    n_bins = math.ceil(length_s / HISTOGRAM_BIN_S)
    out = np.zeros((len(receivers), n_bands, n_bins))
    volumes = [inside_volume_m3(r.position_m, box.size_m) for r in receivers]

    directions = _random_directions(rng, n_rays)
    cos_source = directions @ source_aim
    energy = np.stack(
        [
            _FULL_SPHERE_SR / n_rays * source_pattern.gain(cos_source, float(f)) ** 2
            for f in box.band_centers_hz
        ],
        axis=1,
    )
    start_energy = np.maximum(energy.max(axis=1), np.finfo(np.float64).tiny)
    position = np.repeat(source_m[None, :], n_rays, axis=0)
    travelled = np.zeros(n_rays)
    reflections = np.zeros(n_rays, dtype=np.int64)
    scattered = np.zeros(n_rays, dtype=bool)
    max_path_m = length_s * box.speed_m_s
    alive = np.ones(n_rays, dtype=bool)

    while np.any(alive):
        idx = np.nonzero(alive)[0]
        p, u = position[idx], directions[idx]
        with np.errstate(divide="ignore", invalid="ignore"):
            to_wall = np.where(u > 0, (box.size_m - p) / u, np.where(u < 0, -p / u, np.inf))
        axis = np.argmin(to_wall, axis=1)
        segment = to_wall[np.arange(idx.size), axis]
        counts = scattered[idx] | (reflections[idx] >= count_from_order)

        for j, receiver in enumerate(receivers):
            rel = receiver.position_m - p
            along = np.einsum("ij,ij->i", rel, u)
            perp2 = np.einsum("ij,ij->i", rel, rel) - along**2
            half = np.sqrt(np.maximum(RECEIVER_RADIUS_M**2 - perp2, 0.0))
            chord = np.clip(along + half, 0.0, segment) - np.clip(along - half, 0.0, segment)
            hit = counts & (perp2 < RECEIVER_RADIUS_M**2) & (chord > 0.0)
            if not np.any(hit):
                continue
            at_m = travelled[idx][hit] + np.clip(along[hit], 0.0, segment[hit])
            in_time = at_m < max_path_m
            if not np.any(in_time):
                continue
            rows = np.nonzero(hit)[0][in_time]
            at_m = at_m[in_time]
            cos_receiver = -u[rows] @ receiver.aim
            rgain = np.stack(
                [receiver.pattern.gain(cos_receiver, float(f)) ** 2 for f in box.band_centers_hz],
                axis=1,
            )
            contribution = (
                energy[idx[rows]]
                * rgain
                * np.exp(-np.outer(at_m - travelled[idx[rows]], box.air_per_m))
                * (chord[rows] / volumes[j])[:, None]
            )
            bins = (at_m / box.speed_m_s / HISTOGRAM_BIN_S).astype(np.int64)
            for band in range(n_bands):
                out[j, band] += np.bincount(bins, weights=contribution[:, band], minlength=n_bins)[
                    :n_bins
                ]

        # Move to the wall, absorb, reflect.
        position[idx] = np.clip(p + segment[:, None] * u, 0.0, box.size_m)
        travelled[idx] += segment
        high = (u[np.arange(idx.size), axis] > 0).astype(np.int64)
        alpha = box.absorption[axis, high]  # (n, n_bands)
        energy[idx] *= (1.0 - alpha) * np.exp(-np.outer(segment, box.air_per_m))
        reflections[idx] += 1
        new_u = u.copy()
        new_u[np.arange(idx.size), axis] *= -1.0
        scatter = rng.random(idx.size) < box.scattering
        if np.any(scatter):
            normals = np.zeros((int(scatter.sum()), _AXES))
            normals[np.arange(normals.shape[0]), axis[scatter]] = np.where(
                high[scatter] == 1, -1.0, 1.0
            )
            new_u[scatter] = _lambert(rng, normals)
            scattered[idx[scatter]] = True
        directions[idx] = new_u
        alive[idx] = (travelled[idx] < max_path_m) & (
            energy[idx].max(axis=1) > _MIN_RELATIVE_ENERGY * start_energy[idx]
        )
    return out


def noise_tail(
    histogram: NDArray[np.float64],
    band_filter: BandSplitter,
    *,
    fs_hz: float,
    n_samples: int,
    seed: int,
) -> NDArray[np.float64]:
    """Impulse response whose band energy per bin follows ``histogram`` (shape (bands, bins)).

    Args:
        histogram: Energy per band and ``HISTOGRAM_BIN_S`` bin.
        band_filter: Octave bank whose bands match the histogram's.
        fs_hz: Sample rate.
        n_samples: Length of the response.
        seed: Random seed of the noise.
    """
    rng = np.random.default_rng(seed)
    bin_samples = round(HISTOGRAM_BIN_S * fs_hz)
    n_bins = min(histogram.shape[1], math.ceil(n_samples / bin_samples))
    out = np.zeros(n_samples)
    # One white sequence for every band: the bank's bands sum to one in amplitude, not in
    # energy, so independent noise per band would lose 17 % of the energy (review B1').
    white = rng.standard_normal(n_samples)
    for band in range(histogram.shape[0]):
        envelope = np.repeat(np.sqrt(histogram[band, :n_bins] / bin_samples), bin_samples)
        envelope = np.pad(envelope, (0, max(0, n_samples - envelope.size)))[:n_samples]
        noise = white * envelope
        out += np.asarray(band_filter.analysis(noise, band=band), dtype=np.float64).reshape(
            n_samples
        )
    return out
