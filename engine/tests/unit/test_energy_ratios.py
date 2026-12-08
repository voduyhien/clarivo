"""Unit tests for clarity and definition (ISO 3382-1 Annex A), task 2.1."""

import math

import numpy as np
import pytest

from clarivo.dsp.energy_ratios import clarity_db, definition
from clarivo.dsp.errors import InsufficientDynamicRangeError, InvalidParameterError

FS_HZ = 48_000.0
T_S = 0.8
K = 6.0 * math.log(10.0) / (T_S * FS_HZ)  # energy decay per sample for a 60 dB decay in T_S
N = round(4.0 * T_S * FS_HZ)  # 240 dB of decay: the truncated tail is far below float precision


def _exponential_ir() -> np.ndarray:
    return np.sqrt(np.exp(-K * np.arange(N)))


def _exact_clarity_db(early_ms: float) -> float:
    # Geometric sums of q^n, q = exp(-K): early (1 - q^Ne)/(1 - q), late (q^Ne - q^N)/(1 - q).
    n_early = round(early_ms * 1e-3 * FS_HZ)
    q = math.exp(-K)
    return 10.0 * math.log10((1.0 - q**n_early) / (q**n_early - q**N))


class TestClarity:
    @pytest.mark.parametrize("early_ms", [50.0, 80.0])
    def test_exponential_decay_matches_the_closed_form(self, early_ms: float) -> None:
        # ISO 3382-1:2009 A.2.4 (clause to verify): C_te = 10·lg(E(0..te) / E(te..inf)).
        c = clarity_db(_exponential_ir(), fs_hz=FS_HZ, early_ms=early_ms, truncation_samples=N)
        assert c == pytest.approx(_exact_clarity_db(early_ms), abs=1e-9)

    def test_continuous_closed_form_for_reference(self) -> None:
        # Sanity check of the textbook formula C50 = 10·lg(exp(0.05·13.82/T) - 1); the discrete
        # sum differs from the integral by under 0.01 dB at 48 kHz.
        c50 = clarity_db(_exponential_ir(), fs_hz=FS_HZ, early_ms=50.0, truncation_samples=N)
        continuous = 10.0 * math.log10(math.exp(0.05 * 6.0 * math.log(10.0) / T_S) - 1.0)
        assert c50 == pytest.approx(continuous, abs=0.01)

    def test_truncation_drops_the_late_energy_beyond_it(self) -> None:
        full = clarity_db(_exponential_ir(), fs_hz=FS_HZ, early_ms=50.0, truncation_samples=N)
        short = clarity_db(_exponential_ir(), fs_hz=FS_HZ, early_ms=50.0, truncation_samples=4_800)
        assert short > full

    def test_truncation_inside_the_early_window_is_refused(self) -> None:
        with pytest.raises(InsufficientDynamicRangeError, match="50"):
            clarity_db(_exponential_ir(), fs_hz=FS_HZ, early_ms=50.0, truncation_samples=2_000)

    def test_response_without_late_energy_is_refused(self) -> None:
        ir = np.zeros(4_800)
        ir[:100] = 1.0
        with pytest.raises(InsufficientDynamicRangeError, match="both before and after"):
            clarity_db(ir, fs_hz=FS_HZ, early_ms=50.0, truncation_samples=ir.size)

    @pytest.mark.parametrize("early_ms", [0.0, -5.0, math.nan])
    def test_invalid_early_time_is_refused(self, early_ms: float) -> None:
        with pytest.raises(InvalidParameterError):
            clarity_db(_exponential_ir(), fs_hz=FS_HZ, early_ms=early_ms, truncation_samples=N)

    def test_truncation_beyond_the_response_is_refused(self) -> None:
        with pytest.raises(InvalidParameterError):
            clarity_db(_exponential_ir(), fs_hz=FS_HZ, early_ms=50.0, truncation_samples=N + 1)


class TestDefinition:
    def test_definition_and_clarity_are_two_views_of_one_ratio(self) -> None:
        # D50 = E_early / E_total, so C50 = 10·lg(D50 / (1 - D50)).
        ir = _exponential_ir()
        d50 = definition(ir, fs_hz=FS_HZ, early_ms=50.0, truncation_samples=N)
        c50 = clarity_db(ir, fs_hz=FS_HZ, early_ms=50.0, truncation_samples=N)
        assert 10.0 * math.log10(d50 / (1.0 - d50)) == pytest.approx(c50, abs=1e-9)

    def test_silent_response_is_refused(self) -> None:
        with pytest.raises(InsufficientDynamicRangeError, match="no energy"):
            definition(np.zeros(4_800), fs_hz=FS_HZ, early_ms=50.0, truncation_samples=4_800)

    def test_definition_is_a_fraction(self) -> None:
        d50 = definition(_exponential_ir(), fs_hz=FS_HZ, early_ms=50.0, truncation_samples=N)
        assert 0.0 < d50 < 1.0
