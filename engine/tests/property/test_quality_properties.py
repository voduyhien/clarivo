"""Property tests for band levels and run-to-run spread (task 1.3)."""

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from clarivo.dsp.bands import band_levels_db, third_octave_bands
from clarivo.dsp.quality import level_spread_db

FS_HZ = 48_000.0
FREQS_HZ = np.fft.rfftfreq(4_800, d=1.0 / FS_HZ)  # 10 Hz bins
BANDS = third_octave_bands(200.0, 8_000.0)
seeds = st.integers(min_value=0, max_value=2**32 - 1)


@settings(deadline=None, max_examples=50)
@given(seed=seeds, n_runs=st.integers(min_value=2, max_value=6))
def test_spread_is_non_negative_and_ignores_run_order(seed: int, n_runs: int) -> None:
    rng = np.random.default_rng(seed)
    runs = rng.normal(0.0, 3.0, size=(n_runs, 40))
    spread = level_spread_db(runs)
    assert np.all(spread >= 0.0)
    np.testing.assert_array_equal(level_spread_db(rng.permutation(runs, axis=0)), spread)


@settings(deadline=None, max_examples=50)
@given(seed=seeds)
def test_band_level_ignores_phase(seed: int) -> None:
    # Band levels use |H|² only: any phase, including a pure delay, leaves them unchanged.
    rng = np.random.default_rng(seed)
    magnitude = rng.uniform(0.1, 2.0, size=FREQS_HZ.size)
    phase = rng.uniform(-np.pi, np.pi, size=FREQS_HZ.size)
    plain = band_levels_db(magnitude.astype(np.complex128), FREQS_HZ, BANDS)
    rotated = band_levels_db(
        (magnitude * np.exp(1j * phase)).astype(np.complex128), FREQS_HZ, BANDS
    )
    # Only floating-point rounding of |m·e^{jφ}|² differs: relative 1e-15 on the power, far below
    # 1e-9 dB.
    np.testing.assert_allclose(rotated, plain, atol=1e-9)
