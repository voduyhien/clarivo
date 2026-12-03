"""Unit tests for building the DSP matrix G (zone x lobe) from Tesira settings (ADR-0010)."""

import math
from uuid import UUID

import numpy as np
import pytest

from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.model.dsp_matrix import Crosspoint, DspMatrixSettings, lobe_to_zone
from clarivo.model.errors import InvalidDspParameterError, InvalidMatrixError

FS_HZ = 48_000.0
N_FFT = 1_024
FREQS = np.fft.rfftfreq(N_FFT, d=1.0 / FS_HZ)
L1, L2 = LobeId(UUID(int=1)), LobeId(UUID(int=2))
Z1, Z2 = ZoneId(UUID(int=11)), ZoneId(UUID(int=12))


def _g(settings: DspMatrixSettings) -> np.ndarray:
    return lobe_to_zone(settings, zone_ids=(Z1, Z2), lobe_ids=(L1, L2), freqs_hz=FREQS).values


class TestLobeToZone:
    def test_shape_and_ids(self) -> None:
        g = lobe_to_zone(
            DspMatrixSettings(crosspoints={(Z1, L1): Crosspoint(level_db=0.0, delay_ms=0.0)}),
            zone_ids=(Z1, Z2),
            lobe_ids=(L1, L2),
            freqs_hz=FREQS,
        )
        assert g.values.shape == (len(FREQS), 2, 2)
        assert g.row_ids == (Z1, Z2)
        assert g.column_ids == (L1, L2)

    def test_magnitude_is_the_sum_of_gain_stages_in_db(self) -> None:
        settings = DspMatrixSettings(
            crosspoints={(Z2, L1): Crosspoint(level_db=-6.0, delay_ms=0.0)},
            input_gain_db={L1: 3.0},
            master_db=-2.0,
            zone_level_db={Z2: -1.0},
        )
        magnitude_db = 20.0 * np.log10(np.abs(_g(settings)[:, 1, 0]))
        # -6 + 3 - 2 - 1 = -6 dB; one log10 of a power of ten rounds by ~1e-15 dB.
        np.testing.assert_allclose(magnitude_db, -6.0, atol=1e-12)

    def test_muted_crosspoints_are_zero(self) -> None:
        settings = DspMatrixSettings(crosspoints={(Z1, L1): Crosspoint(level_db=0.0, delay_ms=0.0)})
        g = _g(settings)
        assert np.all(g[:, 0, 1] == 0.0)
        assert np.all(g[:, 1, :] == 0.0)

    def test_delay_phase_matches_rfft_of_a_delayed_impulse(self) -> None:
        # Locks the sign convention of CLAUDE.md §4: a positive delay of d samples is
        # exp(-j*2*pi*k*d/N) at bin k, exactly what numpy.fft.rfft gives for a delayed impulse.
        d_samples = 37
        settings = DspMatrixSettings(
            crosspoints={(Z1, L1): Crosspoint(level_db=0.0, delay_ms=1_000.0 * d_samples / FS_HZ)}
        )
        impulse = np.zeros(N_FFT)
        impulse[d_samples] = 1.0
        # Phase error from computing 2*pi*f*tau in floating point: well under 1e-9 at N = 1024.
        np.testing.assert_allclose(_g(settings)[:, 0, 0], np.fft.rfft(impulse), atol=1e-9)

    def test_common_latency_adds_to_every_crosspoint(self) -> None:
        crosspoints = {
            (Z1, L1): Crosspoint(level_db=0.0, delay_ms=2.0),
            (Z2, L2): Crosspoint(level_db=0.0, delay_ms=0.0),
        }
        without = _g(DspMatrixSettings(crosspoints=crosspoints))
        with_latency = _g(DspMatrixSettings(crosspoints=crosspoints, common_latency_ms=1.5))

        expected_factor = np.exp(-2j * np.pi * FREQS * 1.5e-3)
        np.testing.assert_allclose(with_latency[:, 0, 0], without[:, 0, 0] * expected_factor)
        np.testing.assert_allclose(with_latency[:, 1, 1], without[:, 1, 1] * expected_factor)

    def test_unknown_ids_in_settings_are_rejected(self) -> None:
        stranger = LobeId(UUID(int=99))
        for settings in (
            DspMatrixSettings(crosspoints={(Z1, stranger): Crosspoint(level_db=0.0, delay_ms=0.0)}),
            DspMatrixSettings(crosspoints={}, input_gain_db={stranger: 0.0}),
            DspMatrixSettings(crosspoints={}, zone_level_db={ZoneId(UUID(int=98)): 0.0}),
        ):
            with pytest.raises(InvalidDspParameterError, match="unknown"):
                _g(settings)


class TestValidation:
    @pytest.mark.parametrize(
        ("level_db", "delay_ms"),
        [(math.nan, 0.0), (math.inf, 0.0), (0.0, -0.1), (0.0, math.nan), (0.0, math.inf)],
    )
    def test_invalid_crosspoint_is_rejected(self, level_db: float, delay_ms: float) -> None:
        with pytest.raises(InvalidDspParameterError):
            Crosspoint(level_db=level_db, delay_ms=delay_ms)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"master_db": math.nan},
            {"common_latency_ms": -1.0},
            {"common_latency_ms": math.inf},
            {"input_gain_db": {L1: math.nan}},
            {"zone_level_db": {Z1: math.inf}},
        ],
    )
    def test_invalid_settings_are_rejected(self, kwargs: dict[str, object]) -> None:
        with pytest.raises(InvalidDspParameterError):
            DspMatrixSettings(crosspoints={}, **kwargs)  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        "freqs", [np.zeros((2, 2)), np.array([]), np.array([100.0, 50.0]), np.array([-1.0, 1.0])]
    )
    def test_invalid_frequency_axis_is_rejected(self, freqs: np.ndarray) -> None:
        settings = DspMatrixSettings(crosspoints={(Z1, L1): Crosspoint(level_db=0.0, delay_ms=1.0)})
        with pytest.raises(InvalidMatrixError):
            lobe_to_zone(settings, zone_ids=(Z1, Z2), lobe_ids=(L1, L2), freqs_hz=freqs)
