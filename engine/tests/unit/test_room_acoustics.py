"""Unit tests for per-band room-acoustic parameters (ISO 3382-1), task 2.1."""

import dataclasses
import math

import numpy as np
import pytest

from clarivo.dsp.bands import Band, octave_bands, third_octave_bands
from clarivo.dsp.decay import LundebyResult, find_onset
from clarivo.dsp.errors import InvalidParameterError
from clarivo.dsp.filterbank import apply_band_filter, design_band_filter
from clarivo.dsp.room_acoustics import (
    MIN_INR_T30_DB,
    Estimate,
    analyse_ir,
    decay_parameters,
)
from dsp_signals import expected_band_energy, exponential_noise_ir

FS_HZ = 48_000.0
T60_VALUES_S = (0.3, 0.6, 1.2, 2.0)
ALL_BANDS = (*octave_bands(63.0, 8_000.0), *third_octave_bands(50.0, 10_000.0))
# Phase file task 2.1: synthetic IR with a known RT, T30 error < 2 %.
REQUIRED_RELATIVE_ERROR = 0.02
# Floor of the deterministic test signals, re their peak energy: well below the 45 dB T30 needs.
NOISE_FLOOR_DB = -80.0


def _band_impulse_response(band: Band, n: int) -> np.ndarray:
    impulse = np.zeros(n)
    impulse[0] = 1.0
    return apply_band_filter(impulse, design_band_filter(band, fs_hz=FS_HZ))


def _expected_band_signal(band: Band, t60_s: float, *, time_reversed: bool) -> np.ndarray:
    """sqrt of the exact mean band energy of decaying white noise, plus a flat floor, from onset."""
    n = round(1.5 * t60_s * FS_HZ)
    energy = expected_band_energy(
        t60_s=t60_s,
        n_samples=n,
        fs_hz=FS_HZ,
        band_impulse_response=_band_impulse_response(band, n),
        time_reversed=time_reversed,
    )
    energy = energy + float(np.max(energy)) * 10.0 ** (NOISE_FLOOR_DB / 10.0)
    signal: np.ndarray = np.sqrt(energy)
    return signal[find_onset(signal) :]


def _value(estimate: Estimate) -> float:
    assert estimate.value is not None, estimate.reason
    return estimate.value


class TestEstimate:
    def test_holds_a_value_or_a_reason(self) -> None:
        assert Estimate.of(1.5).value == 1.5
        invalid = Estimate.invalid("INR 30 dB < 45 dB")
        assert invalid.value is None
        assert invalid.reason == "INR 30 dB < 45 dB"

    @pytest.mark.parametrize(("value", "reason"), [(None, None), (1.0, "x"), (math.nan, None)])
    def test_must_be_exactly_one_of_value_or_reason(
        self, value: float | None, reason: str | None
    ) -> None:
        with pytest.raises(InvalidParameterError):
            Estimate(value=value, reason=reason)


class TestDecayParametersAccuracy:
    @pytest.mark.parametrize("t60_s", T60_VALUES_S)
    @pytest.mark.parametrize("band", ALL_BANDS, ids=lambda b: f"{b.center_hz:.0f}")
    def test_decay_times_are_within_2_percent_in_every_band(self, band: Band, t60_s: float) -> None:
        # The exact mean band energy removes the random scatter of one noise realisation, so the
        # only error left is the one the method adds (filter, Lundeby, regression).
        params = decay_parameters(
            _expected_band_signal(band, t60_s, time_reversed=True), fs_hz=FS_HZ
        )
        for estimate in (params.edt_s, params.t20_s, params.t30_s):
            assert estimate.value is not None, estimate.reason
            assert estimate.value == pytest.approx(t60_s, rel=REQUIRED_RELATIVE_ERROR)

    def test_forward_filtering_would_bias_edt_in_low_third_octaves(self) -> None:
        # Why decay analysis filters time-reversed (Rasmussen et al. 1991): forward, the filter's
        # own ringing adds to the early decay; at 100 Hz, 1/3 octave, T = 0.3 s EDT reads ~45 %
        # long (time-reversed: under 0.1 %).
        (band,) = third_octave_bands(100.0, 100.0)
        forward = decay_parameters(
            _expected_band_signal(band, 0.3, time_reversed=False), fs_hz=FS_HZ
        )
        assert forward.edt_s.value is not None
        assert forward.edt_s.value > 1.10 * 0.3


class TestDecayParametersValidity:
    def test_high_noise_invalidates_t30_but_not_t20_or_edt(self) -> None:
        # 40 dB above the noise: T20 needs 35 dB, T30 45 dB (ISO 3382-1, clause to verify).
        ir = exponential_noise_ir(
            t60_s=0.8, fs_hz=FS_HZ, length_s=2.0, noise_floor_db=-40.0, seed=5
        )
        params = decay_parameters(ir, fs_hz=FS_HZ)
        assert params.t30_s.value is None
        assert params.t30_s.reason is not None
        assert f"{MIN_INR_T30_DB:g} dB" in params.t30_s.reason
        assert params.t20_s.value is not None
        assert params.edt_s.value is not None
        assert params.curvature_percent.value is None

    def test_a_decay_that_stops_short_gives_a_reason_despite_a_high_inr(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The INR gate passes, but a tail compensation as large as the response itself keeps the
        # Schroeder curve above -10 dB, so no evaluation range is reached. The decay-time error
        # must surface as a reason. Lundeby is stubbed because a real decay with an INR this high
        # never stops short; the branch guards a disagreement between the two estimates.
        ir = exponential_noise_ir(t60_s=0.5, fs_hz=FS_HZ, length_s=1.0, seed=7)
        stub = LundebyResult(
            truncation_samples=ir.size,
            tail_energy=10.0 * float(np.sum(ir**2)),
            noise_level_db=-100.0,
            late_decay_db_per_s=-120.0,
            inr_db=100.0,
        )
        monkeypatch.setattr("clarivo.dsp.room_acoustics.lundeby", lambda *_a, **_k: stub)
        params = decay_parameters(ir, fs_hz=FS_HZ)
        for estimate in (params.edt_s, params.t20_s, params.t30_s):
            assert estimate.value is None
            assert estimate.reason is not None
            assert "does not reach" in estimate.reason
        assert params.inr_db == 100.0

    def test_noise_only_gives_reasons_everywhere(self) -> None:
        noise = np.random.default_rng(6).standard_normal(round(FS_HZ))
        params = decay_parameters(noise, fs_hz=FS_HZ)
        assert all(
            e.value is None and e.reason
            for e in (params.edt_s, params.t20_s, params.t30_s, params.curvature_percent)
        )
        assert params.inr_db is None


class TestAnalyseIr:
    def _ir(self, seed: int, noise_floor_db: float = -80.0) -> np.ndarray:
        tail = exponential_noise_ir(
            t60_s=1.2, fs_hz=FS_HZ, length_s=2.5, noise_floor_db=noise_floor_db, seed=seed
        )
        return np.concatenate([np.zeros(100), tail])

    def test_reports_the_onset_and_one_entry_per_band(self) -> None:
        bands = octave_bands(125.0, 4_000.0)
        result = analyse_ir(self._ir(1), fs_hz=FS_HZ, bands=bands)
        assert result.onset_s == pytest.approx(100 / FS_HZ, abs=1 / FS_HZ)
        assert [b.band for b in result.bands] == list(bands)

    def test_mean_t30_and_c50_over_realisations_match_the_decay(self) -> None:
        # One noise realisation scatters T30 by about 1.5 % (1 standard deviation) in the 1 kHz
        # octave at T = 1.2 s; the mean of 8 brings that to about 0.5 %, so 2 % holds with margin.
        # Expected C50 of an exponential decay: 10·lg(exp(0.05·13.82/T) - 1) = -2.28 dB for 1.2 s;
        # the early window holds about 35 degrees of freedom per band, so 8 realisations give
        # about 0.3 dB of scatter: 0.5 dB.
        bands = octave_bands(1_000.0, 4_000.0)
        results = [analyse_ir(self._ir(seed), fs_hz=FS_HZ, bands=bands) for seed in range(8)]
        expected_c50 = 10.0 * math.log10(math.exp(0.05 * 6.0 * math.log(10.0) / 1.2) - 1.0)
        for i in range(len(bands)):
            t30 = [_value(r.bands[i].t30_s) for r in results]
            c50 = [_value(r.bands[i].c50_db) for r in results]
            assert np.mean(t30) == pytest.approx(1.2, rel=REQUIRED_RELATIVE_ERROR)
            assert np.mean(c50) == pytest.approx(expected_c50, abs=0.5)

    def test_d50_matches_c50(self) -> None:
        (entry,) = analyse_ir(self._ir(2), fs_hz=FS_HZ, bands=octave_bands(1_000.0, 1_000.0)).bands
        assert entry.c50_db.value is not None and entry.d50.value is not None
        d50 = entry.d50.value
        assert 10.0 * math.log10(d50 / (1.0 - d50)) == pytest.approx(entry.c50_db.value, abs=1e-9)

    def test_noise_only_gives_reasons_for_every_parameter(self) -> None:
        noise = np.random.default_rng(7).standard_normal(round(FS_HZ))
        (entry,) = analyse_ir(noise, fs_hz=FS_HZ, bands=octave_bands(1_000.0, 1_000.0)).bands
        assert entry.c50_db.value is None and entry.c50_db.reason
        assert entry.d50.value is None and entry.inr_db is None

    def test_truncation_before_50_ms_invalidates_the_energy_ratios(self) -> None:
        # T = 0.06 s with the noise 40 dB down: the decay meets the noise at 40 ms, inside the
        # 50 ms early window (Lundeby places it at about 42 ms for this seed).
        ir = exponential_noise_ir(
            t60_s=0.06, fs_hz=FS_HZ, length_s=1.0, noise_floor_db=-40.0, seed=8
        )
        (entry,) = analyse_ir(ir, fs_hz=FS_HZ, bands=octave_bands(1_000.0, 1_000.0)).bands
        assert entry.c50_db.value is None
        assert entry.c50_db.reason is not None and "50 ms" in entry.c50_db.reason

    def test_decay_times_come_from_time_reversed_filtering(self) -> None:
        # Review of task 2.1, B4: fails if analyse_ir filtered forward for the decay times. At
        # 100 Hz, 1/3 octave, T = 0.3 s the mean EDT over 30 realisations reads 1.23 T (standard
        # error 0.09) through the pipeline and 1.85 T (0.11) with forward filtering; 1.5 T lies
        # three standard errors from each. (The +23 % is the bias of single-realisation EDT in a
        # band this narrow, B·T = 7, not a filter effect.)
        (band,) = third_octave_bands(100.0, 100.0)
        edt = []
        for seed in range(30):
            ir = np.concatenate(
                [
                    np.zeros(200),
                    exponential_noise_ir(
                        t60_s=0.3, fs_hz=FS_HZ, length_s=1.0, noise_floor_db=-80.0, seed=seed
                    ),
                ]
            )
            value = analyse_ir(ir, fs_hz=FS_HZ, bands=(band,)).bands[0].edt_s.value
            if value is not None:
                edt.append(value)
        assert len(edt) >= 25
        assert np.mean(edt) < 1.5 * 0.3

    @pytest.mark.parametrize(("t60_s", "floor_db"), [(0.5, -60.0), (0.8, -50.0)])
    def test_low_bands_with_a_noise_floor_report_a_finite_inr_and_sane_times(
        self, t60_s: float, floor_db: float
    ) -> None:
        # Review of task 2.1, B1: a heuristic "no noise floor" used to set INR = inf in narrow
        # low bands, so noise-filled T20/T30 up to 7.7 x true passed the gates. Over 20
        # realisations: every INR is finite, and the median of the valid T30 in each band is
        # within 10 % (measured medians 0.98-1.05; single values scatter 6-20 % here).
        bands = (*octave_bands(63.0, 1_000.0), *third_octave_bands(100.0, 200.0))
        results = [
            analyse_ir(
                exponential_noise_ir(
                    t60_s=t60_s, fs_hz=FS_HZ, length_s=3.0 * t60_s, noise_floor_db=floor_db, seed=s
                ),
                fs_hz=FS_HZ,
                bands=bands,
            )
            for s in range(20)
        ]
        for i, band in enumerate(bands):
            inr = [v for r in results if (v := r.bands[i].inr_db) is not None]
            assert all(math.isfinite(v) for v in inr), band
            t30 = [v for r in results if (v := r.bands[i].t30_s.value) is not None]
            assert len(t30) >= 10, band
            assert float(np.median(t30)) == pytest.approx(t60_s, rel=0.10), band

    def test_band_above_nyquist_is_refused(self) -> None:
        with pytest.raises(InvalidParameterError, match="Nyquist"):
            analyse_ir(self._ir(3), fs_hz=16_000.0, bands=octave_bands(7_900.0, 8_000.0))

    def test_result_is_immutable(self) -> None:
        result = analyse_ir(self._ir(4), fs_hz=FS_HZ, bands=octave_bands(1_000.0, 1_000.0))
        with pytest.raises(dataclasses.FrozenInstanceError):
            result.onset_s = 0.0  # type: ignore[misc]
