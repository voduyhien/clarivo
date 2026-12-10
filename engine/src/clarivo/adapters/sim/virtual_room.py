"""A virtual box room that produces the four transfer matrices D, M, S, H (task 2.4, ADR-0007).

Hybrid model (decision V9, chosen by Hiển: a pure image-source box decays 9-56 % slower than
Eyring, because the flutter between floor and ceiling never scatters):

- **Early, exact:** image sources up to ``ism_max_order`` (J. B. Allen and D. A. Berkley, "Image
  method for efficiently simulating small-room acoustics", JASA 65(4), 1979). ``pyroomacoustics``
  gives the image positions and each image's wall attenuation per octave band; Clarivo builds the
  response itself so that any directivity can be used (its own patterns stop at a hypercardioid,
  an MXA920 lobe is narrower). Every image adds ``(1 m / d) · g_src · g_rcv · β(band) ·
  e^(-m(band)·d/2)`` at delay ``d / c`` with an exact fractional delay (windowed sinc), where
  ``g_src`` is taken along the ray *leaving the real source* (the image direction with the axes of
  an odd number of reflections flipped) and ``g_rcv`` along the arriving ray. Each band's train is
  filtered by a zero-phase octave filter bank whose bands sum to one.
- **Late, scattered:** seeded ray tracing (``ray_tracing.py``) for every path with a scattered
  reflection or more than ``ism_max_order`` specular ones, turned into band-shaped noise.

Normalisation: every path is relative to its source's on-axis free field at 1 m (amplitude
``1 m / d``). For D and M this is the normalisation by ``talker_reference_1m`` (ADR-0012), with
one difference: the reference's own 1 m propagation delay is not removed, so arrival times stay
absolute. All matrices are dimensionless, as stored matrices are (CLAUDE.md §11).

Modelling assumptions (decisions V3-V6 and V9 of task 2.4, for Hiển): frequency-independent,
rotationally symmetric directivity; seats hear with an omni ear; a zone is the plain sum of its
loudspeakers at equal level (ADR-0011); only box rooms; one scattering coefficient for every
surface; devices closer to a surface than ``SURFACE_CLEARANCE_M`` are simulated that far inside.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Hashable, Sequence
from dataclasses import dataclass, field
from typing import Final

import numpy as np
import scipy.signal
from numpy.typing import NDArray

from clarivo.adapters.sim.constants import SPEED_OF_SOUND_M_S
from clarivo.adapters.sim.directivity import (
    CARDIOID,
    MXA920_APERTURE_M,
    OMNI,
    SOFT_CARDIOID,
    DirectivityPattern,
    GaussianBeam,
)
from clarivo.adapters.sim.errors import InvalidSimulationParameterError, UnsupportedRoomError
from clarivo.adapters.sim.ray_tracing import (
    BandSplitter,
    TraceBox,
    TraceReceiver,
    energy_histograms,
    noise_tail,
)
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.domain.geometry import Direction3D, Point3D
from clarivo.domain.people import MeasurementPointId, SeatId, TalkerPositionId
from clarivo.domain.room import Room
from clarivo.model.transfer_matrix import TransferMatrix

_LOGGER = logging.getLogger(__name__)

# Octave band centres of the absorption data, the usual 125 Hz - 4 kHz of material tables.
ABSORPTION_BAND_CENTERS_HZ: Final = (125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0)
# Air: energy attenuation per metre at 20 °C, 30-50 % relative humidity, 125 Hz - 8 kHz
# (pyroomacoustics ``air_absorption_table``, after ISO 9613-1). Bands above are held.
AIR_ATTENUATION_PER_M: Final = (0.0001, 0.0003, 0.0006, 0.001, 0.0019, 0.0058, 0.0203)
AIR_BAND_CENTERS_HZ: Final = (125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0)
# A device closer than this to a wall, the floor or the ceiling is simulated this far inside:
# a source on a surface would merge with its own image (a flush-mounted ceiling speaker).
SURFACE_CLEARANCE_M: Final = 0.1
# Windowed-sinc fractional delay: 81 taps (Hann window), as pyroomacoustics uses.
FRACTIONAL_DELAY_TAPS: Final = 81
# Octave filter bank of the band trains (pyroomacoustics OctaveBandsFactory); with this FFT size
# its bands sum to one within 0.4 % (measured on an impulse).
_FILTER_BANK_FFT: Final = 512
_LOWEST_BAND_HZ: Final = 125.0
# Hybrid model (decision V9 of task 2.4, chosen by Hiển): exact image sources up to order 3 for
# the direct sound and first reflections, scattered rays for the rest. 0.3 is a typical
# scattering coefficient for a furnished, occupied room (Vorländer 2020, Table 11.1: to verify).
DEFAULT_ISM_MAX_ORDER: Final = 3
DEFAULT_SCATTERING: Final = 0.3
# Rays per source: 20 000 keeps the late histogram's bin-to-bin spread small at 1 ms bins.
DEFAULT_RAYS: Final = 20_000
# Loudspeaker band (V10, agreed with Hiển): real loudspeakers limit the loop's band; without it
# the virtual loop could ring far above any prediction band. 70 Hz - 16 kHz, close to a ceiling
# loudspeaker.
DEFAULT_SPEAKER_BAND_HZ: Final = (70.0, 16_000.0)
# Butterworth prototype order; the band-pass has twice this order (4), gentle like a real
# ceiling loudspeaker's roll-off.
SPEAKER_BAND_ORDER: Final = 2
# Lobe side lobes (V3): -15 dB, on the cautious side for feedback (real MXA920 side lobes in the
# mid band are not published; to measure on the bench).
DEFAULT_LOBE_FLOOR_DB: Final = -15.0
# A band centre matches a data centre within 1 % (nominal 1 kHz against exact 1 000.0 Hz).
_BAND_MATCH_RATIO: Final = 1.01
# A lobe aim shorter than this has no direction.
_MIN_AIM_LENGTH_M: Final = 1e-3
# The talker reference R is the talker simulator's direct sound 1 m in front, on axis (ADR-0010).
TALKER_REFERENCE_DISTANCE_M: Final = 1.0
_RECTANGLE_CORNERS: Final = 4
_DISTINCT_COORDINATES: Final = 2


@dataclass(frozen=True, slots=True)
class OctaveAbsorption:
    """Random-incidence energy absorption coefficients at 125 Hz - 4 kHz.

    Attributes:
        coeffs: One coefficient per band of ``ABSORPTION_BAND_CENTERS_HZ``, each in (0, 1).
    """

    coeffs: tuple[float, ...]

    def __post_init__(self) -> None:
        if len(self.coeffs) != len(ABSORPTION_BAND_CENTERS_HZ):
            msg = f"need {len(ABSORPTION_BAND_CENTERS_HZ)} coefficients, got {len(self.coeffs)}"
            raise InvalidSimulationParameterError(msg)
        for alpha in self.coeffs:
            if not (math.isfinite(alpha) and 0.0 < alpha < 1.0):
                msg = f"absorption coefficients must be in (0, 1), got {alpha!r}"
                raise InvalidSimulationParameterError(msg)

    @classmethod
    def uniform(cls, alpha: float) -> OctaveAbsorption:
        """Return the same coefficient in every band."""
        return cls((alpha,) * len(ABSORPTION_BAND_CENTERS_HZ))


@dataclass(frozen=True, slots=True)
class SurfaceAbsorption:
    """Absorption of the six surfaces of the box (west = low x, south = low y)."""

    floor: OctaveAbsorption
    ceiling: OctaveAbsorption
    west: OctaveAbsorption
    east: OctaveAbsorption
    south: OctaveAbsorption
    north: OctaveAbsorption

    @classmethod
    def uniform(cls, absorption: OctaveAbsorption) -> SurfaceAbsorption:
        """Return the same absorption on every surface."""
        return cls(*(absorption,) * 6)


@dataclass(frozen=True, slots=True)
class VirtualRoomConfig:
    """Simulation settings.

    Attributes:
        fs_hz: Sample rate.
        absorption: Surface absorption.
        ir_length_s: Length of every impulse response.
        air_absorption: Include air absorption (ISO 9613-1 table above).
        speaker_pattern: Loudspeaker directivity about ``Speaker.aim`` (V4).
        talker_pattern: Talker directivity about its facing direction (V5).
        lobe_floor_db: Side-lobe level of the lobes' Gaussian beams (V3).
        lobe_aperture_m: Array size limiting the lobe width at low frequency (V3); ``None``
            for a frequency-independent lobe.
        scattering: Scattering coefficient of every surface (V9), frequency independent.
        n_rays: Rays traced per source for the late part.
        ism_max_order: Highest order of the exact image sources; higher orders are traced.
        seed: Seed of the random rays and noise; the same seed gives the same room.
        speaker_band_hz: Band of every loudspeaker (V10), a causal Butterworth band-pass on S
            and H; ``None`` for a full-band loudspeaker.
    """

    fs_hz: float
    absorption: SurfaceAbsorption
    ir_length_s: float
    air_absorption: bool = True
    speaker_pattern: DirectivityPattern = CARDIOID
    talker_pattern: DirectivityPattern = SOFT_CARDIOID
    lobe_floor_db: float = DEFAULT_LOBE_FLOOR_DB
    lobe_aperture_m: float | None = MXA920_APERTURE_M
    scattering: float = DEFAULT_SCATTERING
    n_rays: int = DEFAULT_RAYS
    ism_max_order: int = DEFAULT_ISM_MAX_ORDER
    seed: int = 0
    speaker_band_hz: tuple[float, float] | None = DEFAULT_SPEAKER_BAND_HZ

    def __post_init__(self) -> None:
        if self.speaker_band_hz is not None:
            low, high = self.speaker_band_hz
            if not (0.0 < low < high < self.fs_hz / 2):
                band = self.speaker_band_hz
                msg = f"speaker_band_hz must satisfy 0 < low < high < fs/2, got {band}"
                raise InvalidSimulationParameterError(msg)
        if not (math.isfinite(self.scattering) and 0.0 <= self.scattering <= 1.0):
            msg = f"scattering must be in [0, 1], got {self.scattering!r}"
            raise InvalidSimulationParameterError(msg)
        if self.n_rays < 1 or self.ism_max_order < 0:
            msg = (
                f"need n_rays >= 1 and ism_max_order >= 0, got {self.n_rays}, {self.ism_max_order}"
            )
            raise InvalidSimulationParameterError(msg)
        if not (math.isfinite(self.fs_hz) and self.fs_hz > 0.0):
            msg = f"fs_hz must be positive, got {self.fs_hz!r}"
            raise InvalidSimulationParameterError(msg)
        if not (math.isfinite(self.ir_length_s) and self.ir_length_s > 0.0):
            msg = f"ir_length_s must be positive, got {self.ir_length_s!r}"
            raise InvalidSimulationParameterError(msg)

    @property
    def ir_samples(self) -> int:
        """Number of samples of every impulse response."""
        return round(self.ir_length_s * self.fs_hz)


@dataclass(frozen=True, slots=True)
class BoxRoom:
    """An axis-aligned box: ``x0..x0 + width``, ``y0..y0 + depth``, ``0..height`` in metres."""

    width_m: float
    depth_m: float
    height_m: float
    origin_x_m: float = 0.0
    origin_y_m: float = 0.0

    def __post_init__(self) -> None:
        for size in (self.width_m, self.depth_m, self.height_m):
            if not (math.isfinite(size) and size > 2 * SURFACE_CLEARANCE_M):
                msg = f"box sizes must exceed {2 * SURFACE_CLEARANCE_M} m, got {size!r}"
                raise UnsupportedRoomError(msg)

    @property
    def origin_m(self) -> NDArray[np.float64]:
        """``[x0, y0, 0]``: the room-frame position of the box corner."""
        return np.array([self.origin_x_m, self.origin_y_m, 0.0])

    @property
    def size_m(self) -> NDArray[np.float64]:
        """``[width, depth, height]``."""
        return np.array([self.width_m, self.depth_m, self.height_m])

    def local(self, point: NDArray[np.float64], what: str) -> NDArray[np.float64]:
        """Return ``point`` (room frame) in box coordinates, kept off the surfaces.

        Raises:
            UnsupportedRoomError: If the point lies outside the box.
        """
        local = point - np.array([self.origin_x_m, self.origin_y_m, 0.0])
        if np.any(local < 0.0) or np.any(local > self.size_m):
            msg = f"{what} at {tuple(point.round(3))} m is outside the room"
            raise UnsupportedRoomError(msg)
        clipped = np.clip(local, SURFACE_CLEARANCE_M, self.size_m - SURFACE_CLEARANCE_M)
        if not np.array_equal(clipped, local):
            _LOGGER.info("%s simulated %s m inside the nearest surface", what, SURFACE_CLEARANCE_M)
        return np.asarray(clipped, dtype=np.float64)


def box_of(room: Room) -> BoxRoom:
    """Return the box of a room whose outline is an axis-aligned rectangle.

    Raises:
        UnsupportedRoomError: For any other outline (ADR-0007: box rooms only, V6).
    """
    xs = sorted({v.x.value_m for v in room.outline.vertices})
    ys = sorted({v.y.value_m for v in room.outline.vertices})
    corners = {(v.x.value_m, v.y.value_m) for v in room.outline.vertices}
    if (
        len(room.outline.vertices) != _RECTANGLE_CORNERS
        or len(corners) != _RECTANGLE_CORNERS
        or len(xs) != _DISTINCT_COORDINATES
        or len(ys) != _DISTINCT_COORDINATES
    ):
        msg = f"room {room.name!r}: only an axis-aligned rectangle can be simulated"
        raise UnsupportedRoomError(msg)
    return BoxRoom(
        width_m=xs[1] - xs[0],
        depth_m=ys[1] - ys[0],
        height_m=room.ceiling_height.value_m,
        origin_x_m=xs[0],
        origin_y_m=ys[0],
    )


@dataclass(frozen=True, slots=True, eq=False)
class Emitter:
    """A point source: position (room frame, m), aim and directivity."""

    position_m: NDArray[np.float64]
    aim: Direction3D
    pattern: DirectivityPattern


@dataclass(frozen=True, slots=True, eq=False)
class Receiver:
    """A point receiver: position (room frame, m), aim and directivity."""

    position_m: NDArray[np.float64]
    aim: Direction3D
    pattern: DirectivityPattern


def _unit(direction: Direction3D) -> NDArray[np.float64]:
    return np.array([direction.x, direction.y, direction.z])


def _held(
    values: Sequence[float], centers: Sequence[float], wanted: Sequence[float]
) -> list[float]:
    """Value of the nearest band at or below each wanted centre (held above the last one)."""
    out = []
    for center in wanted:
        below = [v for v, c in zip(values, centers, strict=True) if c <= center * _BAND_MATCH_RATIO]
        out.append(below[-1] if below else values[0])
    return out


@dataclass(frozen=True, slots=True, eq=False)
class _Images:
    """Image sources of one emitter, in box coordinates."""

    positions: NDArray[np.float64]  # (3, n)
    flips: NDArray[np.float64]  # (3, n): -1 on axes with an odd number of reflections
    orders: NDArray[np.int64]  # (n,)
    damping: NDArray[np.float64]  # (n_bands, n)


_WALL_SIDES: Final = (("west", "east"), ("south", "north"), ("floor", "ceiling"))


def _seed(*parts: int) -> int:
    """A stable seed for one source (and receiver) from the configured seed."""
    return int(np.random.SeedSequence(list(parts)).generate_state(1)[0])


@dataclass(slots=True)
class _Simulator:
    box: BoxRoom
    config: VirtualRoomConfig
    bank: BandSplitter = field(init=False)
    centers: list[float] = field(init=False)
    air: NDArray[np.float64] = field(init=False)
    kernel_offsets: NDArray[np.int64] = field(init=False)
    trace_box: TraceBox = field(init=False)

    def __post_init__(self) -> None:
        # Lazy: importing pyroomacoustics loads sounddevice when it is installed, which only
        # adapters/audio_dvs may do at import time (CLAUDE.md §2).
        import pyroomacoustics as pra  # noqa: PLC0415

        bank = pra.acoustics.OctaveBandsFactory(
            base_frequency=_LOWEST_BAND_HZ, fs=self.config.fs_hz, n_fft=_FILTER_BANK_FFT
        )
        self.bank = bank
        self.centers = [float(c) for c in bank.centers]
        centers = self.centers
        air = _held(AIR_ATTENUATION_PER_M, AIR_BAND_CENTERS_HZ, centers)
        self.air = np.array(air) if self.config.air_absorption else np.zeros(len(centers))
        half = FRACTIONAL_DELAY_TAPS // 2
        self.kernel_offsets = np.arange(-half, half + 1)
        bands = self._band_absorption()
        self.trace_box = TraceBox(
            size_m=self.box.size_m,
            absorption=np.array([[bands[low], bands[high]] for low, high in _WALL_SIDES]),
            scattering=self.config.scattering,
            air_per_m=self.air,
            speed_m_s=SPEED_OF_SOUND_M_S,
            band_centers_hz=np.array(self.centers),
        )

    def _band_absorption(self) -> dict[str, list[float]]:
        centers = self.centers
        surfaces = self.config.absorption
        return {
            name: _held(getattr(surfaces, name).coeffs, ABSORPTION_BAND_CENTERS_HZ, centers)
            for pair in _WALL_SIDES
            for name in pair
        }

    def images(self, source_m: NDArray[np.float64]) -> _Images:
        """Image sources up to ``config.ism_max_order``."""
        import pyroomacoustics as pra  # noqa: PLC0415 - lazy, see __post_init__

        centers = self.centers
        materials = {
            name: pra.Material({"coeffs": coeffs, "center_freqs": centers})
            for name, coeffs in self._band_absorption().items()
        }
        room = pra.ShoeBox(
            self.box.size_m,
            fs=self.config.fs_hz,
            materials=materials,
            max_order=self.config.ism_max_order,
        )
        room.add_source(source_m)
        room.add_microphone(self.box.size_m / 2)
        room.image_source_model()
        src = room.sources[0]
        images = np.asarray(src.images, dtype=np.float64)
        period = 2.0 * self.box.size_m[:, None]
        even = np.isclose(np.mod(images - source_m[:, None] + period / 2, period), period / 2)
        return _Images(
            positions=images,
            flips=np.where(even, 1.0, -1.0),
            orders=np.asarray(src.orders, dtype=np.int64),
            damping=np.asarray(src.damping, dtype=np.float64),
        )

    def early(self, images: _Images, source: Emitter, receiver: Receiver) -> NDArray[np.float64]:
        """Specular part up to the image order, exact fractional delays (box coordinates)."""
        n = self.config.ir_samples
        source_aim = _unit(source.aim)
        receiver_aim = _unit(receiver.aim)
        arriving = images.positions - receiver.position_m[:, None]  # receiver -> image
        distance = np.linalg.norm(arriving, axis=0)
        leaving = -arriving / distance * images.flips  # the ray as it left the real source
        cos_source = source_aim @ leaving
        cos_receiver = receiver_aim @ (arriving / distance)
        gain = (
            np.stack(
                [
                    source.pattern.gain(cos_source, f) * receiver.pattern.gain(cos_receiver, f)
                    for f in self.centers
                ]
            )
            / distance
        )  # (bands, images)
        delay = distance / SPEED_OF_SOUND_M_S * self.config.fs_hz
        half = FRACTIONAL_DELAY_TAPS // 2
        keep = delay < n - half - 1
        # The rays carry the scattered share of every reflection, so an image keeps only the
        # specular share (1 - s) per reflection, in energy (review B2).
        specular = (1.0 - self.config.scattering) ** (images.orders[keep] / 2.0)
        band_amp = images.damping[:, keep] * (
            specular * gain[:, keep] * np.exp(-0.5 * self.air[:, None] * distance[keep])
        )
        start = np.floor(delay[keep]).astype(np.int64)
        taps = self.kernel_offsets[None, :] - (delay[keep] - start)[:, None]
        kernel = np.sinc(taps) * 0.5 * (1.0 + np.cos(np.pi * taps / (half + 1)))
        index = (start[:, None] + self.kernel_offsets[None, :] + half).ravel()
        size = n + 2 * half
        out = np.zeros(n)
        for band in range(band_amp.shape[0]):
            weights = (band_amp[band][:, None] * kernel).ravel()
            train = np.bincount(index, weights=weights, minlength=size)[half : half + n]
            out += np.asarray(self.bank.analysis(train, band=band), dtype=np.float64).reshape(n)
        return out

    def responses(
        self, source: Emitter, receivers: list[Receiver], source_index: int
    ) -> list[NDArray[np.float64]]:
        """Full responses (early specular + late traced) of one source at local receivers."""
        config = self.config
        local_source = Emitter(
            self.box.local(source.position_m, "source"), source.aim, source.pattern
        )
        images = self.images(local_source.position_m)
        histograms = energy_histograms(
            self.trace_box,
            local_source.position_m,
            _unit(source.aim),
            source.pattern,
            [TraceReceiver(r.position_m, _unit(r.aim), r.pattern) for r in receivers],
            n_rays=config.n_rays,
            length_s=config.ir_length_s,
            count_from_order=config.ism_max_order + 1,
            seed=_seed(config.seed, source_index),
        )
        return [
            self.early(images, local_source, receiver)
            + noise_tail(
                histograms[j],
                self.bank,
                fs_hz=config.fs_hz,
                n_samples=config.ir_samples,
                seed=_seed(config.seed, source_index, j),
            )
            for j, receiver in enumerate(receivers)
        ]

    def local(self, receiver: Receiver) -> Receiver:
        """The receiver in box coordinates."""
        return Receiver(
            self.box.local(receiver.position_m, "receiver"), receiver.aim, receiver.pattern
        )


def render_impulse_response(
    box: BoxRoom, emitter: Emitter, receiver: Receiver, config: VirtualRoomConfig
) -> NDArray[np.float64]:
    """Return the impulse response from ``emitter`` to ``receiver`` in ``box``.

    Positions are in the room frame (metres); the response is relative to the emitter's
    on-axis free field at 1 m, ``config.ir_samples`` long, delay 0 = emission.

    Raises:
        UnsupportedRoomError: If a point is outside the box.
    """
    sim = _Simulator(box, config)
    return sim.responses(emitter, [sim.local(receiver)], 0)[0]


@dataclass(frozen=True, slots=True, eq=False)
class ImpulseResponses[RowId: Hashable, ColumnId: Hashable]:
    """Impulse responses of one matrix: ``samples[row, column, n]``, rows = destination.

    Attributes:
        samples: Shape ``(n_rows, n_columns, n_samples)``, dimensionless (re 1 m free field).
        fs_hz: Sample rate.
        row_ids: Id of each row.
        column_ids: Id of each column.
    """

    samples: NDArray[np.float64]
    fs_hz: float
    row_ids: tuple[RowId, ...]
    column_ids: tuple[ColumnId, ...]

    def transfer_matrix(self, *, n_fft: int | None = None) -> TransferMatrix[RowId, ColumnId]:
        """Return the transfer matrix, ``rfft`` of the unsmoothed IRs (CLAUDE.md §4).

        Args:
            n_fft: Transform length (zero padding for a finer grid); default the IR length.
        """
        size = n_fft or self.samples.shape[-1]
        spectra = np.fft.rfft(self.samples, n=size, axis=-1)
        return TransferMatrix(
            freqs_hz=np.fft.rfftfreq(size, 1.0 / self.fs_hz),
            values=np.moveaxis(spectra, -1, 0),
            row_ids=self.row_ids,
            column_ids=self.column_ids,
        )


@dataclass(frozen=True, slots=True, eq=False)
class RoomPaths:
    """The four measured paths of ADR-0010, simulated, and the parts a bench simulator needs."""

    d: ImpulseResponses[SeatId, TalkerPositionId]
    m: ImpulseResponses[LobeId, TalkerPositionId]
    s: ImpulseResponses[SeatId, ZoneId]
    h: ImpulseResponses[LobeId, ZoneId]
    s_by_output: ImpulseResponses[SeatId, int]
    """S by Tesira output channel (columns: output numbers); a zone is the sum of its own."""
    h_by_output: ImpulseResponses[LobeId, int]
    """H by Tesira output channel."""
    point_from_talker: ImpulseResponses[MeasurementPointId, TalkerPositionId]
    """Talkers to the M23 at each measurement point (omni)."""
    point_from_output: ImpulseResponses[MeasurementPointId, int]
    """Tesira output channels to the M23 at each measurement point."""
    reference_from_talker: ImpulseResponses[TalkerPositionId, TalkerPositionId]
    """Talkers to the M23 at each talker's reference point, 1 m in front on axis (rows); a
    talker whose point does not fit in the room has no row."""
    reference_from_output: ImpulseResponses[TalkerPositionId, int]
    """Tesira output channels to the M23 at each talker's reference point."""


def _xyz(point: Point3D) -> NDArray[np.float64]:
    return np.array([point.x.value_m, point.y.value_m, point.z.value_m])


class VirtualRoom:
    """Simulates a domain ``Room`` as a box and returns its paths D, M, S, H."""

    def __init__(self, room: Room, config: VirtualRoomConfig) -> None:
        """Keep the room and settings; nothing is computed until ``paths()``."""
        self._room = room
        self._config = config
        self._paths: RoomPaths | None = None

    def paths(self) -> RoomPaths:
        """Return the four paths, computed once.

        Raises:
            UnsupportedRoomError: If the room is not a box or a device is outside it.
        """
        if self._paths is None:
            self._paths = self._compute()
        return self._paths

    def _compute(self) -> RoomPaths:
        room, config = self._room, self._config
        box = box_of(room)
        sim = _Simulator(box, config)
        floor = room.floor

        talkers = [
            (
                t.id,
                Emitter(
                    _xyz(t.mouth_point(floor)),
                    Direction3D.from_angles(t.facing, 0.0),
                    config.talker_pattern,
                ),
            )
            for t in room.talker_positions
        ]
        by_id = {s.id: s for s in room.speakers}
        outputs = [
            (
                channel.tesira_output,
                [
                    Emitter(_xyz(by_id[sid].position), by_id[sid].aim, config.speaker_pattern)
                    for sid in channel.speaker_ids
                ],
            )
            for zone in room.zones
            for channel in zone.output_channels
        ]
        seats = [
            (
                s.id,
                Receiver(
                    _xyz(s.ear_point(floor)), Direction3D.from_components(0.0, 0.0, 1.0), OMNI
                ),
            )
            for s in room.seats
        ]
        lobes = []
        for array, lobe in room.lobes:
            # Aim from where the array is simulated (kept off the ceiling), not where it is drawn.
            at = box.local(_xyz(array.position), f"array {array.name!r}") + box.origin_m
            aim = _xyz(lobe.aim_point_3d(floor)) - at
            if float(np.linalg.norm(aim)) < _MIN_AIM_LENGTH_M:
                msg = f"lobe {lobe.name!r} is aimed at its own array; it has no direction"
                raise UnsupportedRoomError(msg)
            lobes.append(
                (
                    lobe.id,
                    Receiver(
                        at,
                        Direction3D.from_components(*aim),
                        GaussianBeam(
                            lobe.beam_width_deg, config.lobe_floor_db, config.lobe_aperture_m
                        ),
                    ),
                )
            )

        points = [
            (
                mp.id,
                Receiver(
                    _xyz(mp.mic_point(floor)), Direction3D.from_components(0.0, 0.0, 1.0), OMNI
                ),
            )
            for mp in room.measurement_points
        ]

        # R is measured only where its point fits in the room with the usual clearance; a
        # talker facing a wall within 1 m has no reference (placing the M23 there is refused),
        # and every other path is simulated as usual.
        references = []
        for t in room.talker_positions:
            facing = Direction3D.from_angles(t.facing, 0.0)
            at = _xyz(t.mouth_point(floor)) + TALKER_REFERENCE_DISTANCE_M * np.array(
                [facing.x, facing.y, facing.z]
            )
            local = at - box.origin_m
            if np.all(local >= SURFACE_CLEARANCE_M) and np.all(
                local <= box.size_m - SURFACE_CLEARANCE_M
            ):
                references.append(
                    (t.id, Receiver(at, Direction3D.from_components(0.0, 0.0, 1.0), OMNI))
                )
            else:
                _LOGGER.warning(
                    "talker %s: the point 1 m in front is within %s m of a surface or outside "
                    "the room, so its talker reference is not simulated",
                    t.name or t.id,
                    SURFACE_CLEARANCE_M,
                )

        _LOGGER.info(
            "simulating %d talkers, %d output channels, %d seats, %d lobes, %d points",
            len(talkers),
            len(outputs),
            len(seats),
            len(lobes),
            len(points),
        )
        # Measurement points and talker references come last so that seats and lobes keep their
        # noise seeds.
        receivers = [sim.local(receiver) for _, receiver in [*seats, *lobes, *points, *references]]
        sources: list[tuple[object, list[Emitter]]] = [(tid, [emitter]) for tid, emitter in talkers]
        sources += outputs
        # Every emitter is traced once for all receivers (seats and lobes), with its own seed;
        # a receiver's noise is seeded by its place in that one list, so no two are alike.
        responses = np.zeros((len(receivers), len(sources), config.ir_samples))
        emitter_index = 0
        for col, (_, emitters) in enumerate(sources):
            for emitter in emitters:
                if receivers:
                    responses[:, col] += np.stack(sim.responses(emitter, receivers, emitter_index))
                emitter_index += 1
        n_talkers, n_seats, n_lobes = len(talkers), len(seats), len(lobes)
        talker_part = responses[:, :n_talkers]
        output_part = responses[:, n_talkers:]
        if config.speaker_band_hz is not None:
            sos = scipy.signal.butter(
                SPEAKER_BAND_ORDER,
                config.speaker_band_hz,
                btype="bandpass",
                fs=config.fs_hz,
                output="sos",
            )
            output_part = np.asarray(
                scipy.signal.sosfilt(sos, output_part, axis=-1), dtype=np.float64
            )
        output_numbers = [number for number, _ in outputs]
        zone_part = (
            np.stack(
                [
                    output_part[
                        :, [output_numbers.index(ch.tesira_output) for ch in z.output_channels]
                    ].sum(axis=1)
                    for z in room.zones
                ],
                axis=1,
            )
            if room.zones
            else np.zeros((len(receivers), 0, config.ir_samples))
        )

        def paths[R: Hashable, C: Hashable](
            block: NDArray[np.float64], rows: list[tuple[R, Receiver]], columns: list[C]
        ) -> ImpulseResponses[R, C]:
            return ImpulseResponses(
                samples=np.ascontiguousarray(block),
                fs_hz=config.fs_hz,
                row_ids=tuple(r for r, _ in rows),
                column_ids=tuple(columns),
            )

        talker_ids = [tid for tid, _ in talkers]
        zone_ids = [zone.id for zone in room.zones]
        seat_rows, lobe_rows = slice(0, n_seats), slice(n_seats, n_seats + n_lobes)
        n_points = len(points)
        point_rows = slice(n_seats + n_lobes, n_seats + n_lobes + n_points)
        reference_rows = slice(n_seats + n_lobes + n_points, None)
        return RoomPaths(
            d=paths(talker_part[seat_rows], seats, talker_ids),
            m=paths(talker_part[lobe_rows], lobes, talker_ids),
            s=paths(zone_part[seat_rows], seats, zone_ids),
            h=paths(zone_part[lobe_rows], lobes, zone_ids),
            s_by_output=paths(output_part[seat_rows], seats, output_numbers),
            h_by_output=paths(output_part[lobe_rows], lobes, output_numbers),
            point_from_talker=paths(talker_part[point_rows], points, talker_ids),
            point_from_output=paths(output_part[point_rows], points, output_numbers),
            reference_from_talker=paths(talker_part[reference_rows], references, talker_ids),
            reference_from_output=paths(output_part[reference_rows], references, output_numbers),
        )
