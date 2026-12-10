"""Directivity patterns of the virtual room's sources and receivers (task 2.4).

All patterns are rotationally symmetric about their aim and frequency independent; they are
modelling assumptions recorded for Hiển (decision V3-V5 of task 2.4), not measured polars.
Each returns an amplitude gain from the cosine of the angle off the aim.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final, Protocol

import numpy as np
from numpy.typing import NDArray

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

    def gain(self, cos_off_axis: NDArray[np.float64]) -> NDArray[np.float64]:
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

    def gain(self, cos_off_axis: NDArray[np.float64]) -> NDArray[np.float64]:
        """Return the amplitude gain for each cosine of the angle off the aim."""
        a = self.omni_fraction
        return np.asarray(a + (1.0 - a) * cos_off_axis, dtype=np.float64)


OMNI: Final = CardioidFamily(1.0)
CARDIOID: Final = CardioidFamily(0.5)


@dataclass(frozen=True, slots=True)
class GaussianBeam:
    """A beamformed lobe: Gaussian main lobe in angle, side lobes held at a floor (V3).

    ``g(θ) = max(floor, 2^(-(θ / (w/2))²))``, so ``g = 1/2`` (-6 dB) at half the width ``w``.

    Attributes:
        width_deg: Full beam width ``w`` at -6 dB, ``0 < w < 180``.
        floor_db: Side-lobe level relative to the axis, < 0 dB.
    """

    width_deg: float
    floor_db: float

    def __post_init__(self) -> None:
        w = self.width_deg
        if not (math.isfinite(w) and 0.0 < w < _MAX_BEAM_WIDTH_DEG):
            msg = f"width_deg must be in (0, {_MAX_BEAM_WIDTH_DEG}), got {w!r}"
            raise InvalidSimulationParameterError(msg)
        if not (math.isfinite(self.floor_db) and self.floor_db < 0.0):
            msg = f"floor_db must be finite and below 0 dB, got {self.floor_db!r}"
            raise InvalidSimulationParameterError(msg)

    def gain(self, cos_off_axis: NDArray[np.float64]) -> NDArray[np.float64]:
        """Return the amplitude gain for each cosine of the angle off the aim."""
        theta = np.arccos(np.clip(cos_off_axis, -1.0, 1.0))
        half_width = math.radians(self.width_deg) / 2.0
        main = _HALF_WIDTH_GAIN ** ((theta / half_width) ** 2)
        floor = 10.0 ** (self.floor_db / _AMPLITUDE_DB_FACTOR)
        return np.asarray(np.maximum(main, floor), dtype=np.float64)
