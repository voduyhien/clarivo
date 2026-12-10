"""Directivity patterns of the virtual room's sources and receivers (task 2.4).

All patterns are rotationally symmetric about their aim; they are modelling assumptions agreed
with Hiển (decisions V3-V5 of task 2.4), not measured polars. Each returns an amplitude gain
from the cosine of the angle off the aim at one frequency (an octave band centre).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final, Protocol

import numpy as np
from numpy.typing import NDArray

from clarivo.adapters.sim.constants import SPEED_OF_SOUND_M_S
from clarivo.adapters.sim.errors import InvalidSimulationParameterError

# A beam must open and must stay narrower than a half-space (as domain.devices allows).
_MAX_BEAM_WIDTH_DEG: Final = 180.0
# Amplitude 1/2 (-6.02 dB) at half the beam width: the definition of the width used here.
_HALF_WIDTH_GAIN: Final = 0.5
_AMPLITUDE_DB_FACTOR: Final = 20.0
# Below 1/2 the rear lobe of a cardioid-family pattern turns negative (inverted polarity).
_MIN_OMNI_FRACTION: Final = 0.5


class DirectivityPattern(Protocol):
    """Amplitude gain as a function of the angle off the aim."""

    def gain(self, cos_off_axis: NDArray[np.float64], frequency_hz: float) -> NDArray[np.float64]:
        """Return the amplitude gain for each cosine of the angle off the aim."""
        ...


@dataclass(frozen=True, slots=True)
class CardioidFamily:
    """``g(θ) = A + (1 - A)·cos θ``: omni for ``A = 1``, cardioid for ``A = 0.5``.

    Attributes:
        omni_fraction: ``A``, in ``[0.5, 1]`` so the rear lobe never inverts.
    """

    omni_fraction: float

    def __post_init__(self) -> None:
        a = self.omni_fraction
        if not (math.isfinite(a) and _MIN_OMNI_FRACTION <= a <= 1.0):
            msg = f"omni_fraction must be in [{_MIN_OMNI_FRACTION}, 1], got {a!r}"
            raise InvalidSimulationParameterError(msg)

    def gain(self, cos_off_axis: NDArray[np.float64], frequency_hz: float) -> NDArray[np.float64]:
        """Return the amplitude gain for each cosine of the angle off the aim (any frequency)."""
        del frequency_hz  # frequency independent
        a = self.omni_fraction
        return np.asarray(a + (1.0 - a) * cos_off_axis, dtype=np.float64)


OMNI: Final = CardioidFamily(1.0)
CARDIOID: Final = CardioidFamily(0.5)
# A talker (V5): about 6 dB quieter behind than in front, g(180°) = 0.75 - 0.25 = 1/2.
SOFT_CARDIOID: Final = CardioidFamily(0.75)

# MXA920 aperture: 0.6 m square (Shure spec sheet, 604 mm; to verify on the bench).
MXA920_APERTURE_M: Final = 0.6
# A uniform aperture D has the pattern sinc(D·sin θ/λ) (H. L. Van Trees, "Optimum Array
# Processing", Wiley 2002, §2.4, which gives the half-power point). Its -6 dB point, sinc = 1/2,
# is at sin θ = 0.603·λ/D, solved numerically; the full width is 2·asin(0.603·λ/D), and the
# beam is omni once 0.603·λ/D >= 1. The steering angle is not modelled: a lobe steered θs off
# the array normal sees an aperture D·cos θs and is 1/cos θs wider (assumption, V3).
_APERTURE_HALF_WIDTH_FACTOR: Final = 0.603
# Widest effective beam kept: a beam this wide is practically omni.
_WIDEST_BEAM_DEG: Final = 179.0


@dataclass(frozen=True, slots=True)
class GaussianBeam:
    """A beamformed lobe: Gaussian main lobe in angle, side lobes held at a floor (V3).

    ``g(θ) = max(floor, 2^(-(θ / (w/2))²))``, so ``g = 1/2`` (-6 dB) at half the width ``w``.
    With an aperture, an array cannot be narrower than its diffraction limit, so the width used
    at frequency f is ``max(w, 2·asin(0.603·c / (f·D)))``: below about 1 kHz an MXA920 lobe
    widens, and below about 350 Hz it is omni (decision V3). The simulators evaluate the gain at
    octave-band centres, so near a band crossover the effective pattern is a blend of the two
    centres' patterns, not ``g(f)`` at every frequency.

    Attributes:
        width_deg: Full beam width ``w`` at -6 dB as set, ``0 < w < 180``.
        floor_db: Side-lobe level relative to the axis, < 0 dB.
        aperture_m: Array size ``D``; ``None`` for a frequency-independent beam.
    """

    width_deg: float
    floor_db: float
    aperture_m: float | None = None

    def __post_init__(self) -> None:
        w = self.width_deg
        if not (math.isfinite(w) and 0.0 < w < _MAX_BEAM_WIDTH_DEG):
            msg = f"width_deg must be in (0, {_MAX_BEAM_WIDTH_DEG}), got {w!r}"
            raise InvalidSimulationParameterError(msg)
        if not (math.isfinite(self.floor_db) and self.floor_db < 0.0):
            msg = f"floor_db must be finite and below 0 dB, got {self.floor_db!r}"
            raise InvalidSimulationParameterError(msg)
        if self.aperture_m is not None and not (
            math.isfinite(self.aperture_m) and self.aperture_m > 0.0
        ):
            msg = f"aperture_m must be positive, got {self.aperture_m!r}"
            raise InvalidSimulationParameterError(msg)

    def width_at_deg(self, frequency_hz: float) -> float:
        """The -6 dB full width used at ``frequency_hz``."""
        if self.aperture_m is None or frequency_hz <= 0.0:
            return self.width_deg if self.aperture_m is None else _WIDEST_BEAM_DEG
        sin_half = (
            _APERTURE_HALF_WIDTH_FACTOR * SPEED_OF_SOUND_M_S / (frequency_hz * self.aperture_m)
        )
        if sin_half >= 1.0:
            return _WIDEST_BEAM_DEG
        limit = math.degrees(2.0 * math.asin(sin_half))
        return min(max(self.width_deg, limit), _WIDEST_BEAM_DEG)

    def gain(self, cos_off_axis: NDArray[np.float64], frequency_hz: float) -> NDArray[np.float64]:
        """Return the amplitude gain for each cosine of the angle off the aim."""
        theta = np.arccos(np.clip(cos_off_axis, -1.0, 1.0))
        half_width = math.radians(self.width_at_deg(frequency_hz)) / 2.0
        main = _HALF_WIDTH_GAIN ** ((theta / half_width) ** 2)
        floor = 10.0 ** (self.floor_db / _AMPLITUDE_DB_FACTOR)
        return np.asarray(np.maximum(main, floor), dtype=np.float64)
