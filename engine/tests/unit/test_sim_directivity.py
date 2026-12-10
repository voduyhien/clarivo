"""Directivity patterns of the virtual room (task 2.4, assumptions V3-V5)."""

import math

import numpy as np
import pytest

from clarivo.adapters.sim.directivity import CardioidFamily, GaussianBeam
from clarivo.adapters.sim.errors import InvalidSimulationParameterError


def _cos(angle_deg: float) -> np.ndarray:
    return np.array([math.cos(math.radians(angle_deg))])


class TestGaussianBeam:
    def test_on_axis_is_unity(self) -> None:
        assert GaussianBeam(width_deg=60.0, floor_db=-20.0).gain(_cos(0.0))[0] == pytest.approx(1.0)

    def test_half_width_is_minus_6_db(self) -> None:
        gain = GaussianBeam(width_deg=60.0, floor_db=-20.0).gain(_cos(30.0))[0]
        # -6.02 dB = amplitude 0.5 exactly at half the width (definition of the beam width).
        assert 20 * math.log10(gain) == pytest.approx(-6.02, abs=0.01)

    def test_never_below_the_floor(self) -> None:
        gain = GaussianBeam(width_deg=30.0, floor_db=-20.0).gain(_cos(150.0))[0]
        assert gain == pytest.approx(0.1)

    @pytest.mark.parametrize(("width", "floor"), [(0.0, -20.0), (180.0, -20.0), (60.0, 0.0)])
    def test_rejects_bad_parameters(self, width: float, floor: float) -> None:
        with pytest.raises(InvalidSimulationParameterError):
            GaussianBeam(width_deg=width, floor_db=floor)


class TestCardioidFamily:
    def test_omni_is_flat(self) -> None:
        pattern = CardioidFamily(omni_fraction=1.0)
        assert np.allclose(pattern.gain(np.array([1.0, 0.0, -1.0])), 1.0)

    def test_cardioid_is_null_at_the_back_and_half_at_the_side(self) -> None:
        pattern = CardioidFamily(omni_fraction=0.5)
        assert np.allclose(pattern.gain(np.array([1.0, 0.0, -1.0])), [1.0, 0.5, 0.0])

    @pytest.mark.parametrize("fraction", [0.49, 1.01, math.nan])
    def test_rejects_patterns_with_a_reversed_rear_lobe(self, fraction: float) -> None:
        with pytest.raises(InvalidSimulationParameterError):
            CardioidFamily(omni_fraction=fraction)
