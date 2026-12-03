"""Unit tests for the open-loop model: L_z = G·H, stability margin, regeneration (ADR-0010).

Known answers: the 1x1 case reduces to the classic single loop; a rank-1 G has an analytic
spectral radius. Rounding tolerances: a handful of complex products and one eigen/SVD
decomposition of a matrix of order <= 4 err by ~1e-15 relative; 1e-9 dB is far above that and
far below anything audible.
"""

import math
from uuid import UUID

import numpy as np
import pytest

from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.model.dsp_matrix import Crosspoint, DspMatrixSettings, lobe_to_zone
from clarivo.model.errors import InvalidMatrixError
from clarivo.model.open_loop import (
    analyse_open_loop,
    open_loop_lobe,
    open_loop_zone,
    regeneration_db,
    regeneration_from_radius_db,
    spectral_radius,
    stability_margin_db,
)
from clarivo.model.transfer_matrix import TransferMatrix

ROUNDING_DB = 1e-9
FREQS = np.linspace(0.0, 2_000.0, 201)  # 10 Hz bins
LOBES = tuple(LobeId(UUID(int=i)) for i in range(1, 5))
ZONES = tuple(ZoneId(UUID(int=10 + i)) for i in range(1, 4))


def _g(
    values: np.ndarray,
    zones: tuple[ZoneId, ...] = ZONES,
    lobes: tuple[LobeId, ...] = LOBES,
) -> TransferMatrix[ZoneId, LobeId]:
    return TransferMatrix(freqs_hz=FREQS, values=values, row_ids=zones, column_ids=lobes)


def _h(
    values: np.ndarray,
    lobes: tuple[LobeId, ...] = LOBES,
    zones: tuple[ZoneId, ...] = ZONES,
) -> TransferMatrix[LobeId, ZoneId]:
    return TransferMatrix(freqs_hz=FREQS, values=values, row_ids=lobes, column_ids=zones)


def _random(shape: tuple[int, ...], seed: int, scale: float = 0.3) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return scale * (rng.standard_normal(shape) + 1j * rng.standard_normal(shape))


def _scalar_g(values: np.ndarray) -> TransferMatrix[ZoneId, LobeId]:
    """1 x 1 G from one value per frequency."""
    return _g(values.reshape(len(FREQS), 1, 1), ZONES[:1], LOBES[:1])


def _scalar_h(values: np.ndarray) -> TransferMatrix[LobeId, ZoneId]:
    """1 x 1 H from one value per frequency."""
    return _h(values.reshape(len(FREQS), 1, 1), LOBES[:1], ZONES[:1])


class TestSingleLoop:
    def test_margin_and_regeneration_match_the_scalar_loop(self) -> None:
        g = 0.5 * np.exp(-2j * np.pi * FREQS * 3e-3)
        h = 0.8 * np.exp(1j * np.linspace(0.0, 20.0, len(FREQS)))
        g_mat, h_mat = _scalar_g(g), _scalar_h(h)

        np.testing.assert_allclose(
            stability_margin_db(g_mat, h_mat), -20.0 * np.log10(np.abs(g * h)), atol=ROUNDING_DB
        )
        np.testing.assert_allclose(
            regeneration_db(g_mat, h_mat), -20.0 * np.log10(np.abs(1.0 - g * h)), atol=ROUNDING_DB
        )

    def test_worst_phase_regeneration_equals_the_radius_formula(self) -> None:
        # g·h = 0.7 real positive: the loop adds in phase, so both regeneration measures agree.
        g_mat = _scalar_g(np.full(len(FREQS), 0.7))
        h_mat = _scalar_h(np.ones(len(FREQS)))
        expected = -20.0 * math.log10(1.0 - 0.7)

        np.testing.assert_allclose(regeneration_db(g_mat, h_mat), expected, atol=ROUNDING_DB)
        np.testing.assert_allclose(
            regeneration_from_radius_db(g_mat, h_mat), expected, atol=ROUNDING_DB
        )

    def test_delay_does_not_change_a_single_loop_margin(self) -> None:
        h = _scalar_h(0.6 * np.exp(1j * np.linspace(0.0, 5.0, len(FREQS))))
        margins = [
            stability_margin_db(
                lobe_to_zone(
                    DspMatrixSettings(
                        crosspoints={(ZONES[0], LOBES[0]): Crosspoint(-3.0, delay_ms)}
                    ),
                    zone_ids=ZONES[:1],
                    lobe_ids=LOBES[:1],
                    freqs_hz=FREQS,
                ),
                h,
            )
            for delay_ms in (0.0, 7.3)
        ]
        np.testing.assert_allclose(margins[0], margins[1], atol=ROUNDING_DB)

    def test_unstable_loop_has_negative_margin_and_infinite_radius_regeneration(self) -> None:
        g_mat = _scalar_g(np.full(len(FREQS), 2.0))
        h_mat = _scalar_h(np.ones(len(FREQS)))

        np.testing.assert_allclose(stability_margin_db(g_mat, h_mat), -20.0 * math.log10(2.0))
        assert np.all(np.isinf(regeneration_from_radius_db(g_mat, h_mat)))


class TestMultichannel:
    def test_rank_one_g_has_analytic_spectral_radius(self) -> None:
        # G = a·b^T  =>  L_z = a·(b^T·H) has one non-zero eigenvalue b^T·H·a.
        a = _random((len(FREQS), 3, 1), seed=1)
        b = _random((len(FREQS), 4, 1), seed=2)
        h = _random((len(FREQS), 4, 3), seed=3)
        g_mat = _g(a @ np.swapaxes(b, 1, 2))

        expected = np.abs((np.swapaxes(b, 1, 2) @ h @ a)[:, 0, 0])

        np.testing.assert_allclose(
            spectral_radius(open_loop_zone(g_mat, _h(h))), expected, rtol=1e-9
        )

    def test_zone_and_lobe_side_radii_are_equal(self) -> None:
        g_mat, h_mat = (
            _g(_random((len(FREQS), 3, 4), seed=4)),
            _h(_random((len(FREQS), 4, 3), seed=5)),
        )
        np.testing.assert_allclose(
            spectral_radius(open_loop_zone(g_mat, h_mat)),
            spectral_radius(open_loop_lobe(g_mat, h_mat)),
            rtol=1e-9,
        )
        assert open_loop_zone(g_mat, h_mat).values.shape == (len(FREQS), 3, 3)
        assert open_loop_lobe(g_mat, h_mat).values.shape == (len(FREQS), 4, 4)

    def test_permuting_lobes_and_zones_changes_nothing(self) -> None:
        g, h = _random((len(FREQS), 3, 4), seed=6), _random((len(FREQS), 4, 3), seed=7)
        zone_order, lobe_order = [2, 0, 1], [3, 1, 0, 2]
        permuted_g = _g(
            g[:, zone_order, :][:, :, lobe_order],
            zones=tuple(ZONES[i] for i in zone_order),
            lobes=tuple(LOBES[i] for i in lobe_order),
        )
        # H stays in its original order: open_loop_zone must align it to G by id.
        reference = analyse_open_loop(_g(g), _h(h))
        permuted = analyse_open_loop(permuted_g, _h(h))

        np.testing.assert_allclose(
            permuted.stability_margin_db, reference.stability_margin_db, atol=ROUNDING_DB
        )
        np.testing.assert_allclose(
            permuted.regeneration_db, reference.regeneration_db, atol=ROUNDING_DB
        )

    def test_delay_changes_a_multichannel_margin(self) -> None:
        # Two zones, two lobes, strong cross-coupling in H: the relative delay between the two
        # crosspoints sets the phase between the paths, so rho(L_z) varies with it.
        zones, lobes = ZONES[:2], LOBES[:2]
        h = _h(np.tile([[0.3, 0.25], [0.25, 0.3]], (len(FREQS), 1, 1)), lobes, zones)

        def margin(delay_ms: float) -> np.ndarray:
            settings = DspMatrixSettings(
                crosspoints={
                    (zones[0], lobes[1]): Crosspoint(0.0, 0.0),
                    (zones[1], lobes[0]): Crosspoint(0.0, delay_ms),
                }
            )
            g = lobe_to_zone(settings, zone_ids=zones, lobe_ids=lobes, freqs_hz=FREQS)
            return stability_margin_db(g, h)

        assert np.max(np.abs(margin(0.0) - margin(1.0))) > 1.0


class TestAnalysis:
    def test_critical_frequency_and_band_limit(self) -> None:
        h = np.full(len(FREQS), 0.5, dtype=np.complex128)
        h[100] = 0.9  # 1000 Hz: the most dangerous frequency
        h[180] = 0.8  # 1800 Hz: next worst
        g_mat = _scalar_g(np.full(len(FREQS), 0.5))
        h_mat = _scalar_h(h)

        full = analyse_open_loop(g_mat, h_mat)
        banded = analyse_open_loop(g_mat, h_mat, band_hz=(1_200.0, 2_000.0))

        assert full.critical_frequency_hz == 1_000.0
        assert full.min_margin_db == pytest.approx(-20.0 * math.log10(0.45), abs=ROUNDING_DB)
        assert banded.critical_frequency_hz == 1_800.0
        assert banded.min_margin_db == pytest.approx(-20.0 * math.log10(0.4), abs=ROUNDING_DB)
        np.testing.assert_array_equal(full.freqs_hz, FREQS)

    def test_band_without_frequencies_is_rejected(self) -> None:
        g_mat = _scalar_g(np.full(len(FREQS), 0.5))
        h_mat = _scalar_h(np.ones(len(FREQS)))
        with pytest.raises(InvalidMatrixError, match="band"):
            analyse_open_loop(g_mat, h_mat, band_hz=(2_001.0, 3_000.0))

    def test_all_crosspoints_off_gives_infinite_margin_and_no_regeneration(self) -> None:
        g_mat = _g(np.zeros((len(FREQS), 3, 4)))
        h_mat = _h(_random((len(FREQS), 4, 3), seed=8))

        analysis = analyse_open_loop(g_mat, h_mat)

        assert np.all(np.isposinf(analysis.stability_margin_db))
        np.testing.assert_allclose(analysis.regeneration_db, 0.0, atol=ROUNDING_DB)
        np.testing.assert_allclose(analysis.regeneration_from_radius_db, 0.0, atol=ROUNDING_DB)


class TestAlignment:
    def test_mismatched_ids_are_rejected(self) -> None:
        g_mat = _g(_random((len(FREQS), 3, 4), seed=9))
        other_lobes = (*LOBES[:3], LobeId(UUID(int=99)))
        with pytest.raises(InvalidMatrixError):
            open_loop_zone(g_mat, _h(_random((len(FREQS), 4, 3), seed=10), lobes=other_lobes))

    def test_mismatched_frequency_axes_are_rejected(self) -> None:
        g_mat = _g(_random((len(FREQS), 3, 4), seed=11))
        h_mat = TransferMatrix(
            freqs_hz=FREQS + 1.0,
            values=_random((len(FREQS), 4, 3), seed=12),
            row_ids=LOBES,
            column_ids=ZONES,
        )
        with pytest.raises(InvalidMatrixError, match="frequency"):
            open_loop_zone(g_mat, h_mat)

    def test_spectral_radius_of_a_non_square_matrix_is_rejected(self) -> None:
        with pytest.raises(InvalidMatrixError, match="square"):
            spectral_radius(_g(_random((len(FREQS), 3, 4), seed=13)))  # type: ignore[misc]


class TestKnownAnswersMultichannel:
    def test_lz_entries_are_g_times_h_with_k_not_equal_n(self) -> None:
        g, h = _random((len(FREQS), 3, 4), seed=20), _random((len(FREQS), 4, 3), seed=21)

        lz = open_loop_zone(_g(g), _h(h)).values

        # L_z[z1, z2] = sum over lobes of G[z1, l]·H[l, z2]; never H·G (which is 4 x 4).
        expected = np.einsum("fzl,flk->fzk", g, h)
        np.testing.assert_allclose(lz, expected, rtol=1e-12, atol=1e-15)

    def test_non_normal_loop_regeneration_differs_from_the_radius_formula(self) -> None:
        # G = I, H = [[0, a], [0, 0]]: L_z is nilpotent, so rho = 0 (infinite margin, radius
        # formula 0 dB), yet sigma_max((I - L_z)^-1) = (|a| + sqrt(|a|^2 + 4)) / 2. A
        # max-over-eigenvalues or lobe-side implementation would give 0 dB here.
        a = 0.9
        zones, lobes = ZONES[:2], LOBES[:2]
        g_mat = _g(np.tile(np.eye(2), (len(FREQS), 1, 1)), zones, lobes)
        h_mat = _h(np.tile([[0.0, a], [0.0, 0.0]], (len(FREQS), 1, 1)), lobes, zones)

        analysis = analyse_open_loop(g_mat, h_mat)

        expected_db = 20.0 * math.log10((a + math.sqrt(a**2 + 4.0)) / 2.0)  # 3.7875 dB
        np.testing.assert_allclose(analysis.regeneration_db, expected_db, atol=ROUNDING_DB)
        assert np.all(np.isposinf(analysis.stability_margin_db))
        np.testing.assert_allclose(analysis.regeneration_from_radius_db, 0.0, atol=ROUNDING_DB)

    def test_gating_a_lobe_off_can_reduce_the_margin(self) -> None:
        # Documents why "every lobe open" is not a worst case: two paths partly cancel.
        zones, lobes = ZONES[:1], LOBES[:2]
        h_mat = _h(np.tile([[1.0], [-0.9]], (len(FREQS), 1, 1)), lobes, zones)
        both_open = _g(np.tile([[1.0, 1.0]], (len(FREQS), 1, 1)), zones, lobes)
        lobe_2_gated = _g(np.tile([[1.0, 0.0]], (len(FREQS), 1, 1)), zones, lobes)

        np.testing.assert_allclose(stability_margin_db(both_open, h_mat), 20.0, atol=ROUNDING_DB)
        np.testing.assert_allclose(stability_margin_db(lobe_2_gated, h_mat), 0.0, atol=ROUNDING_DB)

    def test_common_latency_leaves_a_multichannel_margin_unchanged(self) -> None:
        # A common phase factor multiplies every eigenvalue by the same unit phasor.
        zones, lobes = ZONES[:2], LOBES[:2]
        h_mat = _h(_random((len(FREQS), 2, 2), seed=22), lobes, zones)
        crosspoints = {
            (zones[0], lobes[1]): Crosspoint(0.0, 0.0),
            (zones[1], lobes[0]): Crosspoint(-2.0, 1.3),
        }

        def margin(latency_ms: float) -> np.ndarray:
            settings = DspMatrixSettings(crosspoints=crosspoints, common_latency_ms=latency_ms)
            g_mat = lobe_to_zone(settings, zone_ids=zones, lobe_ids=lobes, freqs_hz=FREQS)
            return stability_margin_db(g_mat, h_mat)

        np.testing.assert_allclose(margin(0.0), margin(4.7), atol=ROUNDING_DB)

    def test_relabelling_g_and_h_together_keeps_every_result(self) -> None:
        g, h = _random((len(FREQS), 3, 4), seed=23), _random((len(FREQS), 4, 3), seed=24)
        zone_order, lobe_order = [1, 2, 0], [2, 3, 0, 1]
        zones = tuple(ZONES[i] for i in zone_order)
        lobes = tuple(LOBES[i] for i in lobe_order)
        permuted = analyse_open_loop(
            _g(g[:, zone_order, :][:, :, lobe_order], zones, lobes),
            _h(h[:, lobe_order, :][:, :, zone_order], lobes, zones),
        )
        reference = analyse_open_loop(_g(g), _h(h))

        assert permuted.critical_frequency_hz == reference.critical_frequency_hz
        np.testing.assert_allclose(
            permuted.regeneration_db, reference.regeneration_db, atol=ROUNDING_DB
        )


class TestUnstableAndSingular:
    def test_regeneration_is_infinite_where_the_loop_is_unstable(self) -> None:
        analysis = analyse_open_loop(
            _scalar_g(np.full(len(FREQS), 2.0)), _scalar_h(np.ones(len(FREQS)))
        )
        assert np.all(np.isposinf(analysis.regeneration_db))

    def test_loop_gain_of_exactly_one_is_singular(self) -> None:
        analysis = analyse_open_loop(_scalar_g(np.ones(len(FREQS))), _scalar_h(np.ones(len(FREQS))))
        assert np.all(np.isposinf(analysis.regeneration_db))
        np.testing.assert_array_equal(analysis.stability_margin_db, 0.0)
