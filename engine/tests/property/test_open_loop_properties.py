"""Property tests for the open-loop model (ADR-0010) on random complex matrices, K != N allowed."""

from uuid import UUID

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.model.open_loop import (
    open_loop_lobe,
    open_loop_zone,
    spectral_radius,
    stability_margin_db,
)
from clarivo.model.transfer_matrix import TransferMatrix

FREQS = np.linspace(0.0, 1_000.0, 16)
seeds = st.integers(min_value=0, max_value=2**32 - 1)
n_zones = st.integers(min_value=1, max_value=6)
n_lobes = st.integers(min_value=1, max_value=8)


def _pair(
    k: int, n: int, seed: int
) -> tuple[TransferMatrix[ZoneId, LobeId], TransferMatrix[LobeId, ZoneId]]:
    rng = np.random.default_rng(seed)
    zones = tuple(ZoneId(UUID(int=1_000 + i)) for i in range(k))
    lobes = tuple(LobeId(UUID(int=i)) for i in range(n))

    def complex_normal(shape: tuple[int, ...]) -> np.ndarray:
        return 0.3 * (rng.standard_normal(shape) + 1j * rng.standard_normal(shape))

    g = TransferMatrix(
        freqs_hz=FREQS, values=complex_normal((len(FREQS), k, n)), row_ids=zones, column_ids=lobes
    )
    h = TransferMatrix(
        freqs_hz=FREQS, values=complex_normal((len(FREQS), n, k)), row_ids=lobes, column_ids=zones
    )
    return g, h


@settings(deadline=None, max_examples=60)
@given(k=n_zones, n=n_lobes, seed=seeds)
def test_zone_side_and_lobe_side_radius_are_equal(k: int, n: int, seed: int) -> None:
    g, h = _pair(k, n, seed)

    rho_zone = spectral_radius(open_loop_zone(g, h))
    rho_lobe = spectral_radius(open_loop_lobe(g, h))

    # Eigenvalues are backward stable: the error is ~ machine epsilon times the matrix norm,
    # amplified by the eigenvalue condition number. Random Gaussian matrices of order <= 8 are
    # well conditioned, so 1e-8 relative to the product norm leaves a wide margin; it is still
    # far below any meaningful margin difference.
    scale = 1.0 + np.linalg.norm(g.values, axis=(1, 2)) * np.linalg.norm(h.values, axis=(1, 2))
    np.testing.assert_array_less(np.abs(rho_zone - rho_lobe), 1e-8 * scale)


@settings(deadline=None, max_examples=40)
@given(k=n_zones, n=n_lobes, seed=seeds, gain_db=st.floats(min_value=-40.0, max_value=40.0))
def test_raising_all_g_gains_lowers_margin_by_the_same_db(
    k: int, n: int, seed: int, gain_db: float
) -> None:
    g, h = _pair(k, n, seed)
    louder = TransferMatrix(
        freqs_hz=g.freqs_hz,
        values=g.values * 10.0 ** (gain_db / 20.0),
        row_ids=g.row_ids,
        column_ids=g.column_ids,
    )

    difference = stability_margin_db(g, h) - stability_margin_db(louder, h)

    # rho is homogeneous: rho(c·L) = |c|·rho(L). Rounding in eigvals and log10 only.
    np.testing.assert_allclose(difference, gain_db, atol=1e-8)


@settings(deadline=None, max_examples=40)
@given(k=n_zones, n=n_lobes, seed=seeds, data=st.data())
def test_margin_is_invariant_under_relabelling(
    k: int, n: int, seed: int, data: st.DataObject
) -> None:
    g, h = _pair(k, n, seed)
    zone_order = data.draw(st.permutations(range(k)))
    lobe_order = data.draw(st.permutations(range(n)))
    g_permuted = g.reordered(
        row_ids=[g.row_ids[i] for i in zone_order],
        column_ids=[g.column_ids[i] for i in lobe_order],
    )

    np.testing.assert_allclose(
        stability_margin_db(g_permuted, h), stability_margin_db(g, h), atol=1e-8
    )
