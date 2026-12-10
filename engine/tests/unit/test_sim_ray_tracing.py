"""Ray tracer of the virtual room's late part (task 2.4, decision V9)."""

import numpy as np
import pytest

from clarivo.adapters.sim.directivity import CARDIOID, OMNI, DirectivityPattern
from clarivo.adapters.sim.ray_tracing import TraceBox, TraceReceiver, energy_histograms

SIZE = np.array([20.0, 20.0, 20.0])
SOURCE = np.array([10.0, 10.0, 10.0])
X = np.array([1.0, 0.0, 0.0])


def _box(alpha: float = 0.99, scattering: float = 0.3) -> TraceBox:
    return TraceBox(
        size_m=SIZE,
        absorption=np.full((3, 2, 2), alpha),
        scattering=scattering,
        air_per_m=np.zeros(2),
        speed_m_s=343.0,
    )


def _total(
    at: np.ndarray,
    *,
    n_rays: int = 200_000,
    seed: int = 1,
    source_pattern: DirectivityPattern = OMNI,
) -> float:
    hist = energy_histograms(
        _box(),
        SOURCE,
        X,
        source_pattern,
        [TraceReceiver(at, -X, OMNI)],
        n_rays=n_rays,
        length_s=0.03,
        count_from_order=0,
        seed=seed,
    )
    return float(hist[0, 0].sum())


@pytest.mark.parametrize("distance_m", [2.0, 4.0])
def test_free_field_energy_is_one_over_distance_squared(distance_m: float) -> None:
    # With the direct ray counted, the energy density at d is 1/d² (re 1 m), the image-source
    # normalisation. 10 %: about 1 400 rays cross the sphere at 4 m, so the spread is ~3 %.
    total = _total(SOURCE + distance_m * X)
    assert total == pytest.approx(1.0 / distance_m**2, rel=0.10)


def test_source_directivity_weights_the_rays() -> None:
    behind = SOURCE - 3.0 * X
    # A cardioid aimed along +x has a null behind it; only scattered energy could arrive, and
    # within 30 ms in this large absorbing box none does.
    assert _total(behind, source_pattern=CARDIOID) < 0.02 * _total(behind)


def test_same_seed_same_result_other_seed_differs() -> None:
    at = SOURCE + 3.0 * X
    assert _total(at, n_rays=5_000, seed=3) == _total(at, n_rays=5_000, seed=3)
    assert _total(at, n_rays=5_000, seed=3) != _total(at, n_rays=5_000, seed=4)


def test_specular_rays_below_the_order_are_left_to_the_images() -> None:
    hist = energy_histograms(
        _box(scattering=0.0),
        SOURCE,
        X,
        OMNI,
        [TraceReceiver(SOURCE + 3.0 * X, -X, OMNI)],
        n_rays=50_000,
        length_s=0.03,
        count_from_order=1,
        seed=1,
    )
    # No scattering and only the direct path within 30 ms: nothing may be counted.
    assert hist.sum() == 0.0
