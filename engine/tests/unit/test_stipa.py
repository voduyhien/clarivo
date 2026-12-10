"""STIPA test signal and its analysis (IEC 60268-16:2020 Annex B, TO VERIFY)."""

import math

import numpy as np
import pytest
from scipy.signal import fftconvolve

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.filterbank import apply_band_filter, design_band_filter
from clarivo.dsp.mtf import mtf_from_ir
from clarivo.dsp.sti import (
    MALE_SPEECH_RELATIVE_DB,
    STI_BANDS,
    male_speech_band_levels_dbspl,
    sti_from_modulation_indices,
    sti_from_mtf,
)
from clarivo.dsp.stipa import (
    STIPA_DEFAULT_PEAK_DBFS,
    STIPA_MIN_ANALYSIS_S,
    STIPA_MODULATION_DEPTH,
    STIPA_MODULATION_FREQS_HZ,
    stipa_modulation_indices,
    stipa_signal,
    stipa_sti,
)
from dsp_signals import exponential_noise_ir

FS_HZ = 48_000.0
DURATION_S = 25.0


@pytest.fixture(scope="module")
def signal() -> np.ndarray:
    return stipa_signal(fs_hz=FS_HZ, duration_s=DURATION_S, seed=0)


class TestSignal:
    def test_two_modulation_frequencies_per_band(self) -> None:
        assert len(STIPA_MODULATION_FREQS_HZ) == len(STI_BANDS)
        assert all(len(pair) == 2 for pair in STIPA_MODULATION_FREQS_HZ)

    def test_upper_frequency_is_a_whole_multiple_of_the_lower(self) -> None:
        # The analysis reads both frequencies over one window of whole F1 periods; that window
        # holds whole F2 periods only if F2 / F1 is an integer (5 in every band).
        for f1, f2 in STIPA_MODULATION_FREQS_HZ:
            assert f2 / f1 == pytest.approx(round(f2 / f1), abs=1e-12)

    def test_length_and_peak_level(self, signal: np.ndarray) -> None:
        assert signal.size == round(DURATION_S * FS_HZ)
        peak_dbfs = 20.0 * math.log10(float(np.max(np.abs(signal))))
        assert peak_dbfs == pytest.approx(STIPA_DEFAULT_PEAK_DBFS, abs=1e-9)

    def test_is_deterministic_for_a_seed(self) -> None:
        a = stipa_signal(fs_hz=FS_HZ, duration_s=2.0, seed=7)
        b = stipa_signal(fs_hz=FS_HZ, duration_s=2.0, seed=7)
        c = stipa_signal(fs_hz=FS_HZ, duration_s=2.0, seed=8)
        np.testing.assert_array_equal(a, b)
        assert not np.array_equal(a, c)

    def test_octave_levels_follow_the_male_speech_spectrum(self, signal: np.ndarray) -> None:
        # Each carrier is scaled to its relative level before modulation; the modulation keeps
        # the mean power (mean envelope 1, never below 0), so the bands match within 0.3 dB.
        freqs = np.fft.rfftfreq(signal.size, 1.0 / FS_HZ)
        power = np.abs(np.fft.rfft(signal)) ** 2
        levels = np.array(
            [
                10.0
                * math.log10(float(np.sum(power[(freqs >= b.lower_hz) & (freqs <= b.upper_hz)])))
                for b in STI_BANDS
            ]
        )
        relative = levels - levels[3]
        expected = np.array(MALE_SPEECH_RELATIVE_DB) - MALE_SPEECH_RELATIVE_DB[3]
        np.testing.assert_allclose(relative, expected, atol=0.3)

    def test_signal_needs_a_sample_rate_above_the_8_khz_carrier(self) -> None:
        with pytest.raises(InvalidParameterError, match="sample rate"):
            stipa_signal(fs_hz=16_000.0, duration_s=2.0, seed=0)

    def test_signal_duration_must_be_positive(self) -> None:
        with pytest.raises(InvalidParameterError, match="duration_s"):
            stipa_signal(fs_hz=FS_HZ, duration_s=0.0, seed=0)

    @pytest.mark.parametrize("peak_dbfs", [0.5, math.nan])
    def test_peak_must_not_exceed_full_scale(self, peak_dbfs: float) -> None:
        with pytest.raises(InvalidParameterError, match="peak_dbfs"):
            stipa_signal(fs_hz=FS_HZ, duration_s=1.0, seed=0, peak_dbfs=peak_dbfs)


def _known_depth_recording(duration_s: float, depth: float) -> np.ndarray:
    """Sine carriers at the band centres with an exactly known intensity modulation."""
    t_s = np.arange(round(duration_s * FS_HZ)) / FS_HZ
    out = np.zeros(t_s.size)
    for band, (f1, f2) in zip(STI_BANDS, STIPA_MODULATION_FREQS_HZ, strict=True):
        envelope = 1.0 + depth * (np.sin(2.0 * np.pi * f1 * t_s) - np.sin(2.0 * np.pi * f2 * t_s))
        out += np.sqrt(envelope) * np.sin(2.0 * np.pi * band.center_hz * t_s)
    return out


class TestDepthEstimator:
    @pytest.mark.parametrize("duration_s", [15.0, 15.3, 17.77, 23.5, 25.0])
    def test_a_known_modulation_depth_is_read_exactly(self, duration_s: float) -> None:
        # Review of task 2.2 PR 2, R1: with a separate whole-period window per frequency the
        # F1 component leaked into the F2 estimate (errors of 5-7e-3 on m here). One shared
        # window of whole F1 periods (whole F2 periods too, F2 = 5·F1) leaves the carriers'
        # 2·fc ripple and sample rounding: at most 1.7e-4 measured at these lengths; 5e-4.
        depth = 0.4
        m = stipa_modulation_indices(_known_depth_recording(duration_s, depth), fs_hz=FS_HZ)
        np.testing.assert_allclose(m, depth / STIPA_MODULATION_DEPTH, atol=5e-4)

    def test_analysis_needs_a_sample_rate_above_the_8_khz_band(self) -> None:
        with pytest.raises(InvalidParameterError, match="sample rate"):
            stipa_modulation_indices(np.ones(round(20.0 * 22_050)), fs_hz=22_050.0)


class TestAnalysis:
    def test_a_direct_recording_gives_an_sti_near_one(self, signal: np.ndarray) -> None:
        # Seeds 0-2 measured 0.9905-0.9955 (task 2.2 prototype): the random envelope of the
        # noise carriers scatters single indices down to ~0.95. 0.985 leaves margin for that.
        assert stipa_sti(signal, fs_hz=FS_HZ).sti >= 0.985

    def test_indices_are_normalised_and_capped_at_one(self, signal: np.ndarray) -> None:
        m = stipa_modulation_indices(signal, fs_hz=FS_HZ)
        assert m.shape == (len(STI_BANDS), 2)
        assert np.all((m > 0.9) & (m <= 1.0))

    @pytest.mark.parametrize("seed", [40, 41])
    def test_reverberation_matches_the_indirect_method(self, signal: np.ndarray, seed: int) -> None:
        # Through an exponential decay (T = 1 s) STIPA and the indirect method at the same 14
        # -> 2 modulation frequencies agreed within 0.024 over 12 cases (T = 0.5, 1, 2 s, task
        # 2.2 prototype). The first 1.5 T are skipped: the reverberant field is still building.
        t60_s = 1.0
        ir = exponential_noise_ir(
            t60_s=t60_s, fs_hz=FS_HZ, length_s=2.5 * t60_s, noise_floor_db=-80.0, seed=seed
        )
        recording = fftconvolve(signal, ir)[: signal.size]
        measured = stipa_sti(recording, fs_hz=FS_HZ, settle_s=1.5 * t60_s).sti
        indirect = sti_from_modulation_indices(
            np.array(
                [
                    mtf_from_ir(
                        apply_band_filter(ir, design_band_filter(band, fs_hz=FS_HZ)),
                        fs_hz=FS_HZ,
                        modulation_freqs_hz=pair,
                    )
                    for band, pair in zip(STI_BANDS, STIPA_MODULATION_FREQS_HZ, strict=True)
                ]
            )
        ).sti
        assert measured == pytest.approx(indirect, abs=0.03)

    def test_noise_at_the_signal_level_halves_the_modulation(self, signal: np.ndarray) -> None:
        # Unmodulated noise with the same spectrum and power: m = 1/2, effective SNR 0 dB, STI
        # 0.5; the carrier scatter (±0.05 on m, see above) moves STI by about ±0.03.
        noise = stipa_signal(fs_hz=FS_HZ, duration_s=DURATION_S, seed=1, modulated=False)
        noise *= math.sqrt(float(np.mean(signal**2)) / float(np.mean(noise**2)))
        assert stipa_sti(signal + noise, fs_hz=FS_HZ).sti == pytest.approx(0.5, abs=0.03)

    def test_band_levels_apply_masking_and_threshold(self, signal: np.ndarray) -> None:
        m = stipa_modulation_indices(signal, fs_hz=FS_HZ)
        quiet = male_speech_band_levels_dbspl(20.0)
        with_levels = stipa_sti(signal, fs_hz=FS_HZ, band_levels_dbspl=quiet)
        assert with_levels.sti == sti_from_mtf(m, speech_band_dbspl=quiet).sti
        assert with_levels.sti < stipa_sti(signal, fs_hz=FS_HZ).sti - 0.05

    def test_a_recording_shorter_than_the_minimum_is_refused(self) -> None:
        short = stipa_signal(fs_hz=FS_HZ, duration_s=STIPA_MIN_ANALYSIS_S - 1.0, seed=0)
        with pytest.raises(InvalidSignalError, match="at least"):
            stipa_sti(short, fs_hz=FS_HZ)

    def test_settling_time_counts_against_the_minimum(self, signal: np.ndarray) -> None:
        with pytest.raises(InvalidSignalError, match="at least"):
            stipa_sti(signal, fs_hz=FS_HZ, settle_s=DURATION_S - STIPA_MIN_ANALYSIS_S + 1.0)

    def test_negative_settling_time_is_refused(self, signal: np.ndarray) -> None:
        with pytest.raises(InvalidParameterError, match="settle_s"):
            stipa_sti(signal, fs_hz=FS_HZ, settle_s=-1.0)

    def test_silence_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError, match="energy"):
            stipa_sti(np.zeros(round(20.0 * FS_HZ)), fs_hz=FS_HZ)
