"""Unit tests for the ring-out prediction: CL_Master level at which the loop starts to ring.

Known answers: a 1x1 loop and a rank-1 G have analytic spectral radii; the 1.2-N1 example
(G = [1, 1], H = [1, -0.9]ᵀ) shows a lobe subset that is worse than every lobe open. Rounding
tolerances as in test_open_loop: 1e-9 dB is far above float error and far below audibility.
"""

import math
from uuid import UUID

import numpy as np
import pytest

from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.model.errors import InvalidMatrixError
from clarivo.model.open_loop import open_loop_zone
from clarivo.model.ringout import (
    nyquist_ring_threshold,
    predict_ring_threshold,
    rank_lobe_subsets,
    with_open_lobes,
)
from clarivo.model.transfer_matrix import TransferMatrix

ROUNDING_DB = 1e-9
FREQS = np.linspace(0.0, 2_000.0, 2_001)  # 1 Hz bins
LOBES = tuple(LobeId(UUID(int=i)) for i in range(1, 4))
ZONES = tuple(ZoneId(UUID(int=10 + i)) for i in range(1, 3))
BAND_HZ = (100.0, 1_900.0)


def _g(values: np.ndarray, zones=ZONES, lobes=LOBES) -> TransferMatrix[ZoneId, LobeId]:  # type: ignore[no-untyped-def]
    return TransferMatrix(freqs_hz=FREQS, values=values, row_ids=zones, column_ids=lobes)


def _h(values: np.ndarray, lobes=LOBES, zones=ZONES) -> TransferMatrix[LobeId, ZoneId]:  # type: ignore[no-untyped-def]
    return TransferMatrix(freqs_hz=FREQS, values=values, row_ids=lobes, column_ids=zones)


def _constant(matrix: object) -> np.ndarray:
    """The same matrix at every frequency."""
    values = np.array(matrix, dtype=np.complex128)
    return np.broadcast_to(values, (FREQS.size, *values.shape))


def _off_multiple(value: float, period: float) -> float:
    """Distance from ``value`` to the nearest multiple of ``period``."""
    return abs(value - period * round(value / period))


def _scalar_loop(gain: float, h_of_f: np.ndarray) -> tuple:  # type: ignore[type-arg]
    g = _g(np.full((FREQS.size, 1, 1), gain, dtype=np.complex128), ZONES[:1], LOBES[:1])
    h = _h(h_of_f.reshape(FREQS.size, 1, 1), LOBES[:1], ZONES[:1])
    return g, h


class TestPrediction:
    def test_single_loop_rings_where_the_loop_gain_peaks(self) -> None:
        # |H| peaks at 700 Hz with 0.5; with G = 0.25 the loop gain is 0.125 = -18.06 dB, so
        # CL_Master may rise by +18.06 dB before rho reaches 1.
        h = 0.5 * np.exp(-(((FREQS - 700.0) / 150.0) ** 2)) + 0.01
        g, h_m = _scalar_loop(0.25, h)
        prediction = predict_ring_threshold(g, h_m, band_hz=BAND_HZ)
        assert prediction.master_db == pytest.approx(-20 * math.log10(0.25 * 0.51), abs=0.01)
        assert prediction.frequency_hz == 700.0
        assert prediction.open_lobes == LOBES[:1]

    def test_one_db_on_every_crosspoint_lowers_the_threshold_by_one_db(self) -> None:
        rng = np.random.default_rng(3)
        g_values = rng.standard_normal((FREQS.size, 2, 3)) * 0.2 + 0j
        h_values = rng.standard_normal((FREQS.size, 3, 2)) * 0.2 + 0j
        base = predict_ring_threshold(_g(g_values), _h(h_values), band_hz=BAND_HZ)
        louder = predict_ring_threshold(
            _g(g_values * 10 ** (1 / 20)), _h(h_values), band_hz=BAND_HZ
        )
        assert louder.master_db == pytest.approx(base.master_db - 1.0, abs=ROUNDING_DB)
        assert louder.frequency_hz == base.frequency_hz

    def test_rank_one_g_has_the_analytic_threshold(self) -> None:
        # G = u·vᵀ has a single non-zero eigenvalue vᵀ·H·u of L_z = G·H.
        u = np.array([[1.0], [0.5]])
        v = np.array([[0.3, 0.2, 0.1]])
        h = np.array([[0.4, 0.1], [0.2, 0.3], [0.1, 0.1]])
        expected = -20 * math.log10(abs((v @ h @ u).item()))
        prediction = predict_ring_threshold(_g(_constant(u @ v)), _h(_constant(h)), band_hz=BAND_HZ)
        assert prediction.master_db == pytest.approx(expected, abs=ROUNDING_DB)

    def test_a_silent_loop_cannot_ring(self) -> None:
        g, h = _scalar_loop(0.0, np.full(FREQS.size, 0.5))
        assert predict_ring_threshold(g, h, band_hz=BAND_HZ).master_db == math.inf


class TestLobeSubsets:
    def test_closed_lobes_have_zero_crosspoints(self) -> None:
        g = _g(_constant([[1, 2, 3], [4, 5, 6]]))
        closed = with_open_lobes(g, (LOBES[0], LOBES[2]))
        np.testing.assert_array_equal(closed.values[0], [[1, 0, 3], [4, 0, 6]])
        assert closed.column_ids == LOBES

    def test_unknown_or_no_lobe_is_refused(self) -> None:
        g = _g(_constant([[1, 2, 3], [4, 5, 6]]))
        with pytest.raises(InvalidMatrixError, match="unknown"):
            with_open_lobes(g, (LobeId(UUID(int=99)),))
        with pytest.raises(InvalidMatrixError, match="at least one"):
            with_open_lobes(g, ())

    def test_a_subset_can_be_worse_than_every_lobe_open(self) -> None:
        # Decision 1.2-N1: G = [1, 1], H = [1, -0.9]ᵀ -> rho 0.1 (+20 dB) with both lobes, rho 1
        # (0 dB) with lobe 1 alone.
        lobes = LOBES[:2]
        g = _g(_constant([[1, 1]]), ZONES[:1], lobes)
        h = _h(_constant([[1], [-0.9]]), lobes, ZONES[:1])
        ranked = rank_lobe_subsets(g, h, band_hz=BAND_HZ)
        assert [p.open_lobes for p in ranked] == [(lobes[0],), (lobes[1],), lobes]
        assert ranked[0].master_db == pytest.approx(0.0, abs=ROUNDING_DB)
        assert ranked[-1].master_db == pytest.approx(20.0, abs=ROUNDING_DB)

    def test_a_lobe_without_crosspoints_is_still_named_in_its_subset(self) -> None:
        # Lobe 2 has every crosspoint at zero: its subsets are silent but keep their names.
        lobes = LOBES[:2]
        g = _g(_constant([[0.5, 0.0]]), ZONES[:1], lobes)
        h = _h(_constant([[1.0], [1.0]]), lobes, ZONES[:1])
        ranked = rank_lobe_subsets(g, h, band_hz=BAND_HZ)
        assert [p.open_lobes for p in ranked] == [(lobes[0],), lobes, (lobes[1],)]
        assert math.isinf(ranked[-1].master_db)
        assert math.isnan(ranked[-1].frequency_hz)

    def test_subset_search_is_bounded(self) -> None:
        many = tuple(LobeId(UUID(int=100 + i)) for i in range(13))
        g = _g(np.zeros((FREQS.size, 1, 13), dtype=np.complex128), ZONES[:1], many)
        h = _h(np.zeros((FREQS.size, 13, 1), dtype=np.complex128), many, ZONES[:1])
        with pytest.raises(InvalidMatrixError, match="12 lobes"):
            rank_lobe_subsets(g, h, band_hz=BAND_HZ)


class TestNyquist:
    def test_pure_delay_loop_rings_where_the_phase_is_zero(self) -> None:
        # L = 0.5·exp(-j2πfτ), τ = 10 ms: phase 0 at multiples of 100 Hz, |L| constant, so the
        # phase-aware threshold equals the rho threshold (+6.02 dB) at a multiple of 100 Hz.
        g, h = _scalar_loop(0.5, np.exp(-2j * np.pi * FREQS * 0.010))
        prediction = nyquist_ring_threshold(g, h, band_hz=BAND_HZ)
        assert prediction.master_db == pytest.approx(-20 * math.log10(0.5), abs=1e-6)
        assert _off_multiple(prediction.frequency_hz, 100.0) == pytest.approx(0.0, abs=0.01)

    def test_phase_aware_threshold_is_never_below_the_rho_threshold(self) -> None:
        # rho is the worst case over phase (MacFarlane & Postlethwaite 1977): the first real
        # crossing of +1 needs at least as much gain.
        delay_s = 0.0137
        bump = 0.6 * np.exp(-(((FREQS - 730.0) / 40.0) ** 2)) + 0.05
        g, h = _scalar_loop(1.0, bump * np.exp(-2j * np.pi * FREQS * delay_s))
        rho = predict_ring_threshold(g, h, band_hz=BAND_HZ)
        nyquist = nyquist_ring_threshold(g, h, band_hz=BAND_HZ)
        assert nyquist.master_db >= rho.master_db - ROUNDING_DB
        # With a single smooth |λ| bump the first crossing lies within half a phase period
        # (1 / 2τ = 36.5 Hz) of the peak. Not true in general: another, slightly lower bump at
        # phase 0 can ring first, far from the rho frequency.
        assert abs(nyquist.frequency_hz - rho.frequency_hz) <= 1 / (2 * delay_s) + 1.0
        # At that crossing the loop is real and positive.
        k = round(nyquist.frequency_hz)
        assert np.angle(bump[k] * np.exp(-2j * np.pi * FREQS[k] * delay_s)) == pytest.approx(
            0.0, abs=2 * np.pi * delay_s * 1.0
        )

    def test_without_a_crossing_the_loop_cannot_ring(self) -> None:
        # A constant negative real loop never crosses the positive real axis.
        g, h = _scalar_loop(0.5, np.full(FREQS.size, -1.0 + 0j))
        assert nyquist_ring_threshold(g, h, band_hz=BAND_HZ).master_db == math.inf

    def test_two_decoupled_loops_ring_at_the_weaker_margin(self) -> None:
        # G and H diagonal: the loci are the two scalar loops; the louder one (0.8 vs 0.4) rings
        # first, at a multiple of 1 / 12 ms = 83.3 Hz, at +1.94 dB.
        lobes, zones = LOBES[:2], ZONES[:2]
        g = _g(np.broadcast_to(np.eye(2, dtype=np.complex128), (FREQS.size, 2, 2)), zones, lobes)
        h_values = np.zeros((FREQS.size, 2, 2), dtype=np.complex128)
        h_values[:, 0, 0] = 0.4 * np.exp(-2j * np.pi * FREQS * 0.007)
        h_values[:, 1, 1] = 0.8 * np.exp(-2j * np.pi * FREQS * 0.012)
        prediction = nyquist_ring_threshold(g, _h(h_values, lobes, zones), band_hz=BAND_HZ)
        assert prediction.master_db == pytest.approx(-20 * math.log10(0.8), abs=1e-6)
        assert _off_multiple(prediction.frequency_hz, 1 / 0.012) == pytest.approx(0.0, abs=0.1)


def test_a_band_without_frequencies_is_refused() -> None:
    g, h = _scalar_loop(0.5, np.full(FREQS.size, 0.5 + 0j))
    with pytest.raises(InvalidMatrixError, match="no frequency"):
        nyquist_ring_threshold(g, h, band_hz=(5_000.0, 6_000.0))


class TestNyquistRobustness:
    """Cases where eigenvalue tracking alone fails (review of PR 1)."""

    def _crossing_loci(self) -> tuple[np.ndarray, np.ndarray]:
        # Two loci 0.5·e^{∓jθ(f)} cross the positive real axis in opposite directions at the same
        # frequencies, where the two eigenvalues coincide: nearest-neighbour tracking swaps them.
        theta = 2 * np.pi * FREQS * 0.010
        return 0.5 * np.exp(-1j * theta), 0.5 * np.exp(1j * theta)

    def test_crossing_loci_still_ring(self) -> None:
        a, b = self._crossing_loci()
        lobes, zones = LOBES[:2], ZONES[:2]
        g = _g(np.broadcast_to(np.eye(2, dtype=np.complex128), (FREQS.size, 2, 2)), zones, lobes)
        h_values = np.zeros((FREQS.size, 2, 2), dtype=np.complex128)
        h_values[:, 0, 0], h_values[:, 1, 1] = a, b
        prediction = nyquist_ring_threshold(g, _h(h_values, lobes, zones), band_hz=BAND_HZ)
        assert prediction.master_db == pytest.approx(-20 * math.log10(0.5), abs=1e-6)

    def test_a_coupled_loop_rings_like_its_eigenvalues(self) -> None:
        # G = V (a rotation), H = diag(a, b)·Vᵀ: L_z = V·diag(a, b)·Vᵀ is fully coupled (no zero
        # element) but has the eigenvalues a and b.
        a, b = self._crossing_loci()
        angle = math.radians(30.0)
        v = np.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]])
        lobes, zones = LOBES[:2], ZONES[:2]
        g = _g(_constant(v), zones, lobes)
        diag = np.zeros((FREQS.size, 2, 2), dtype=np.complex128)
        diag[:, 0, 0], diag[:, 1, 1] = a, b
        h = _h(diag @ v.T, lobes, zones)
        assert np.all(np.abs(open_loop_zone(g, h).values) > 0.0)
        prediction = nyquist_ring_threshold(g, h, band_hz=BAND_HZ)
        assert prediction.master_db == pytest.approx(-20 * math.log10(0.5), abs=1e-6)

    def test_a_grid_too_coarse_for_the_loop_delay_is_refused(self) -> None:
        # τ = 34 ms on 7 Hz bins: the phase turns by 2π·0.034·7 = 1.50 rad per bin (> π/4, < π;
        # a turn beyond π aliases and cannot be detected from the samples).
        coarse = np.arange(0.0, 2_000.0, 7.0)
        g = TransferMatrix(
            freqs_hz=coarse,
            values=np.full((coarse.size, 1, 1), 0.5, dtype=np.complex128),
            row_ids=ZONES[:1],
            column_ids=LOBES[:1],
        )
        h = TransferMatrix(
            freqs_hz=coarse,
            values=np.exp(-2j * np.pi * coarse * 0.034).reshape(-1, 1, 1),
            row_ids=LOBES[:1],
            column_ids=ZONES[:1],
        )
        with pytest.raises(InvalidMatrixError, match="too coarse"):
            nyquist_ring_threshold(g, h, band_hz=BAND_HZ)

    def test_a_crossing_between_bins_is_interpolated(self) -> None:
        # τ = 10.3 ms puts the crossings at multiples of 97.09 Hz, between the 1 Hz bins. The
        # chord between two bins understates |λ| by at most cos(Δφ/2), Δφ = 2π·τ·1 Hz = 0.065 rad:
        # 0.0045 dB.
        g, h = _scalar_loop(0.5, np.exp(-2j * np.pi * FREQS * 0.0103))
        prediction = nyquist_ring_threshold(g, h, band_hz=BAND_HZ)
        assert prediction.master_db == pytest.approx(-20 * math.log10(0.5), abs=0.005)
        assert _off_multiple(prediction.frequency_hz, 1 / 0.0103) == pytest.approx(0.0, abs=0.05)


def test_a_loop_that_never_reaches_the_positive_axis_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A constant -0.5 loop never rings (Nyquist), although rho = 0.5: suspicious for a measured
    # H, whose delay always turns the phase, so it is logged.
    g, h = _scalar_loop(0.5, np.full(FREQS.size, -1.0, dtype=np.complex128))
    with caplog.at_level("WARNING", logger="clarivo.model.ringout"):
        prediction = nyquist_ring_threshold(g, h, band_hz=BAND_HZ)
    assert math.isinf(prediction.master_db)
    assert "never rings" in caplog.text
