"""Ray tracer of the virtual room's late part (task 2.4, decision V9)."""

import math

import numpy as np
import pytest

from clarivo.adapters.sim.directivity import CARDIOID, OMNI, DirectivityPattern
from clarivo.adapters.sim.ray_tracing import (
    RECEIVER_RADIUS_M,
    TraceBox,
    TraceReceiver,
    energy_histograms,
    inside_volume_m3,
    noise_tail,
)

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
        band_centers_hz=np.array([500.0, 1000.0]),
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


class _UnitBank:
    """An octave bank stand-in whose bands sum to one in amplitude, as the real bank's do."""

    weights = (0.25, 0.25, 0.5)

    def analysis(self, x: np.ndarray, band: int) -> np.ndarray:
        # Splitting by scaling keeps the test about the energy bookkeeping, not filter design.
        return np.asarray(x * self.weights[band], dtype=np.float64)


def test_a_flat_histogram_gives_the_energy_it_holds() -> None:
    # Review B1: every band holds the full energy of its bin; the bands of the bank split one
    # shared noise, so their sum must hold the histogram's energy, not n_bands times it.
    n_bins = 200
    histogram = np.ones((3, n_bins))
    tail = noise_tail(histogram, _UnitBank(), fs_hz=48_000.0, n_samples=n_bins * 48, seed=1)
    # 9 600 noise samples: the energy estimate spreads by about 2 %.
    assert float(np.sum(tail**2)) == pytest.approx(n_bins, rel=0.05)


def test_receiver_volume_inside_the_room() -> None:
    # Review B3: a sphere 0.1 m below the ceiling has a cap of 0.4 m outside the room.
    r = RECEIVER_RADIUS_M
    cap = math.pi * (r - 0.1) ** 2 * (3 * r - (r - 0.1)) / 3
    full = 4 / 3 * math.pi * r**3
    assert inside_volume_m3(np.array([10.0, 10.0, 19.9]), SIZE) == pytest.approx(
        full - cap, rel=0.01
    )
    assert inside_volume_m3(SOURCE, SIZE) == pytest.approx(full, rel=0.01)


def test_a_flat_histogram_through_the_real_octave_bank_keeps_its_energy() -> None:
    # Review B1': the pyroomacoustics bands sum to one in amplitude; a stand-in bank that sums
    # to one in energy cannot show a loss from independent noise per band.
    import pyroomacoustics as pra  # noqa: PLC0415 - optional 'sim' extra

    bank = pra.acoustics.OctaveBandsFactory(base_frequency=125.0, fs=48_000.0, n_fft=512)
    n_bins = 400
    histogram = np.ones((bank.n_bands, n_bins))
    tail = noise_tail(histogram, bank, fs_hz=48_000.0, n_samples=n_bins * 48, seed=2)
    # 19 200 samples of white noise: the energy estimate spreads by about 1 %; 5 % allows
    # for the bank's reconstruction error (0.4 %) and the bin edges.
    assert float(np.sum(tail**2)) == pytest.approx(n_bins, rel=0.05)
