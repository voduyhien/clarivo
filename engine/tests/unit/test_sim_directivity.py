"""Directivity patterns of the virtual room (task 2.4, assumptions V3-V5)."""

import math

import numpy as np
import pytest

from clarivo.adapters.sim.directivity import SOFT_CARDIOID, CardioidFamily, GaussianBeam
from clarivo.adapters.sim.errors import InvalidSimulationParameterError


def _cos(angle_deg: float) -> np.ndarray:
    return np.array([math.cos(math.radians(angle_deg))])


class TestGaussianBeam:
    def test_on_axis_is_unity(self) -> None:
        assert GaussianBeam(width_deg=60.0, floor_db=-20.0).gain(_cos(0.0), 1000.0)[
            0
        ] == pytest.approx(1.0)

    def test_half_width_is_minus_6_db(self) -> None:
        gain = GaussianBeam(width_deg=60.0, floor_db=-20.0).gain(_cos(30.0), 1000.0)[0]
        # -6.02 dB = amplitude 0.5 exactly at half the width (definition of the beam width).
        assert 20 * math.log10(gain) == pytest.approx(-6.02, abs=0.01)

    def test_never_below_the_floor(self) -> None:
        gain = GaussianBeam(width_deg=30.0, floor_db=-20.0).gain(_cos(150.0), 1000.0)[0]
        assert gain == pytest.approx(0.1)

    @pytest.mark.parametrize(("width", "floor"), [(0.0, -20.0), (180.0, -20.0), (60.0, 0.0)])
    def test_rejects_bad_parameters(self, width: float, floor: float) -> None:
        with pytest.raises(InvalidSimulationParameterError):
            GaussianBeam(width_deg=width, floor_db=floor)


class TestCardioidFamily:
    def test_omni_is_flat(self) -> None:
        pattern = CardioidFamily(omni_fraction=1.0)
        assert np.allclose(pattern.gain(np.array([1.0, 0.0, -1.0]), 1000.0), 1.0)

    def test_cardioid_is_null_at_the_back_and_half_at_the_side(self) -> None:
        pattern = CardioidFamily(omni_fraction=0.5)
        assert np.allclose(pattern.gain(np.array([1.0, 0.0, -1.0]), 1000.0), [1.0, 0.5, 0.0])

    @pytest.mark.parametrize("fraction", [0.49, 1.01, math.nan])
    def test_rejects_patterns_with_a_reversed_rear_lobe(self, fraction: float) -> None:
        with pytest.raises(InvalidSimulationParameterError):
            CardioidFamily(omni_fraction=fraction)


class TestApertureLimitedBeam:
    def test_widens_below_the_diffraction_limit(self) -> None:
        beam = GaussianBeam(width_deg=40.0, floor_db=-15.0, aperture_m=0.6)
        # 2·asin(0.603·343 / (f·0.6)): 40.3° at 1 kHz (just above the set 40°), 87.2° at 500 Hz,
        # omni below about 345 Hz.
        assert beam.width_at_deg(4000.0) == pytest.approx(40.0)
        assert beam.width_at_deg(1000.0) == pytest.approx(40.33, abs=0.01)
        assert beam.width_at_deg(500.0) == pytest.approx(87.17, abs=0.01)
        assert beam.width_at_deg(250.0) == pytest.approx(179.0)

    def test_the_minus_6_db_constant_solves_sinc_one_half(self) -> None:
        # sin(π·u)/(π·u) = 1/2 at u = 0.603 (the aperture's -6 dB point).
        u = 0.603
        assert math.sin(math.pi * u) / (math.pi * u) == pytest.approx(0.5, abs=0.002)

    def test_without_aperture_the_width_is_fixed(self) -> None:
        assert GaussianBeam(width_deg=40.0, floor_db=-15.0).width_at_deg(100.0) == 40.0

    def test_soft_cardioid_is_6_db_down_behind(self) -> None:
        assert 20 * math.log10(SOFT_CARDIOID.gain(np.array([-1.0]), 1000.0)[0]) == pytest.approx(
            -6.02, abs=0.01
        )

    def test_rejects_a_bad_aperture(self) -> None:
        with pytest.raises(InvalidSimulationParameterError):
            GaussianBeam(width_deg=40.0, floor_db=-15.0, aperture_m=0.0)
