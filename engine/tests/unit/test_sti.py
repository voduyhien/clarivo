"""Speech transmission index from modulation transfer, speech and noise levels (IEC 60268-16)."""

import math

import numpy as np
import pytest

from clarivo.dsp.decay import find_onset
from clarivo.dsp.errors import (
    InconsistentTableError,
    InsufficientDynamicRangeError,
    InvalidParameterError,
    InvalidSignalError,
    ResponseTooShortError,
)
from clarivo.dsp.filterbank import apply_band_filter, design_band_filter
from clarivo.dsp.mtf import MODULATION_FREQS_HZ, mtf_from_ir
from clarivo.dsp.sti import (
    MALE_ALPHA,
    MALE_BETA,
    STI_BANDS,
    StiResult,
    auditory_masking_db,
    male_speech_band_levels_dbspl,
    sti_from_modulation_indices,
    sti_from_mtf,
    sti_indirect,
)
from clarivo.dsp.weighting import a_weighting_db, weighted_sum_db
from dsp_signals import exponential_noise_ir

N_BANDS = 7
N_FREQS = len(MODULATION_FREQS_HZ)
# Normal vocal effort, 60 dBA at 1 m (ADR-0012): far above every reception threshold except at
# 125 Hz, so masking and threshold change the results below by well under 0.01.
NORMAL_DBA = 60.0
DECAY_CONSTANT = 6.0 * math.log(10.0)


def _flat_mtf(value: float) -> np.ndarray:
    return np.full((N_BANDS, N_FREQS), value)


def _ti(m: np.ndarray) -> np.ndarray:
    """IEC 60268-16 transmission index: effective SNR clipped to ±15 dB, mapped to [0, 1]."""
    snr = np.clip(10.0 * np.log10(m / (1.0 - m)), -15.0, 15.0)
    return np.asarray((snr + 15.0) / 30.0)


class TestTables:
    def test_seven_octave_bands_from_125_hz_to_8_khz(self) -> None:
        assert len(STI_BANDS) == N_BANDS
        assert STI_BANDS[0].center_hz == pytest.approx(125.0, rel=0.01)
        assert STI_BANDS[-1].center_hz == pytest.approx(8_000.0, rel=0.01)

    def test_weights_give_one_for_a_perfect_channel(self) -> None:
        # sum alpha - sum beta = 1, so STI = 1 when every MTI is 1.
        assert len(MALE_ALPHA) == N_BANDS
        assert len(MALE_BETA) == N_BANDS - 1
        assert sum(MALE_ALPHA) - sum(MALE_BETA) == pytest.approx(1.0, abs=1e-12)

    def test_male_speech_spectrum_sums_to_the_a_weighted_level(self) -> None:
        # The relative band levels are defined re the A-weighted total; the published table is
        # rounded to 0.1 dB, so the A-weighted sum is within 0.1 dB of the requested level.
        levels = male_speech_band_levels_dbspl(NORMAL_DBA)
        centres = np.array([1_000.0 * 2.0**k for k in range(-3, 4)])
        assert weighted_sum_db(levels, centres, a_weighting_db) == pytest.approx(
            NORMAL_DBA, abs=0.1
        )
        np.testing.assert_allclose(levels, [62.9, 62.9, 59.2, 53.2, 47.2, 41.2, 35.2], atol=1e-9)

    @pytest.mark.parametrize(
        ("level_db", "expected_db"),
        [(50.0, -40.0), (65.0, -29.9), (80.0, -19.8), (110.0, -10.0)],
    )
    def test_auditory_masking_slope_follows_the_level(
        self, level_db: float, expected_db: float
    ) -> None:
        assert auditory_masking_db(level_db) == pytest.approx(expected_db, abs=1e-9)

    def test_auditory_masking_steps_by_0_2_db_at_100_db_as_published(self) -> None:
        # 0.5·L - 59.8 reaches -9.8 dB at 100 dB, where the published constant -10 dB takes over.
        assert auditory_masking_db(99.999) == pytest.approx(-9.8005, abs=1e-9)
        assert auditory_masking_db(100.0) == -10.0

    def test_auditory_masking_is_continuous_at_63_and_67_db(self) -> None:
        for edge in (63.0, 67.0):
            assert auditory_masking_db(edge - 1e-9) == pytest.approx(
                auditory_masking_db(edge), abs=1e-6
            )


class TestStiFromMtf:
    def test_a_perfect_channel_gives_one(self) -> None:
        result = sti_from_mtf(
            _flat_mtf(1.0), speech_band_dbspl=male_speech_band_levels_dbspl(NORMAL_DBA)
        )
        assert isinstance(result, StiResult)
        assert result.sti == pytest.approx(1.0, abs=1e-12)
        np.testing.assert_allclose(result.mti, 1.0)

    def test_noise_30_db_above_speech_gives_zero(self) -> None:
        speech = male_speech_band_levels_dbspl(NORMAL_DBA)
        result = sti_from_mtf(
            _flat_mtf(1.0), speech_band_dbspl=speech, noise_band_dbspl=speech + 30.0
        )
        assert result.sti == pytest.approx(0.0, abs=1e-12)

    def test_noise_equal_to_speech_gives_one_half(self) -> None:
        # m = 1/2 gives an effective SNR of 0 dB and TI = 0.5 in every band; masking and the
        # threshold (2 % of the intensity at 125 Hz, far less elsewhere) lower it by < 0.01.
        speech = male_speech_band_levels_dbspl(NORMAL_DBA)
        result = sti_from_mtf(_flat_mtf(1.0), speech_band_dbspl=speech, noise_band_dbspl=speech)
        assert result.sti == pytest.approx(0.5, abs=0.01)
        assert result.sti < 0.5

    @pytest.mark.parametrize("t60_s", [0.5, 1.0, 2.0])
    def test_reverberation_alone_matches_the_transmission_index_of_the_analytic_mtf(
        self, t60_s: float
    ) -> None:
        # Same MTF in every band, so STI = MTI; masking and threshold at 60 dBA change m by at
        # most 2 % (125 Hz), i.e. under 0.005 in STI.
        freqs = np.array(MODULATION_FREQS_HZ)
        m = 1.0 / np.sqrt(1.0 + (2.0 * np.pi * freqs * t60_s / DECAY_CONSTANT) ** 2)
        result = sti_from_mtf(
            np.tile(m, (N_BANDS, 1)), speech_band_dbspl=male_speech_band_levels_dbspl(NORMAL_DBA)
        )
        assert result.sti == pytest.approx(float(np.mean(_ti(m))), abs=0.005)

    def test_louder_lower_band_masks_the_next_band(self) -> None:
        speech = male_speech_band_levels_dbspl(NORMAL_DBA)
        quiet = sti_from_mtf(_flat_mtf(0.6), speech_band_dbspl=speech)
        loud_250 = speech.copy()
        loud_250[1] += 30.0
        masked = sti_from_mtf(_flat_mtf(0.6), speech_band_dbspl=loud_250)
        assert np.all(masked.modulation_indices[2] < quiet.modulation_indices[2])
        np.testing.assert_allclose(masked.modulation_indices[0], quiet.modulation_indices[0])

    def test_speech_near_the_reception_threshold_lowers_sti(self) -> None:
        loud = sti_from_mtf(
            _flat_mtf(1.0), speech_band_dbspl=male_speech_band_levels_dbspl(NORMAL_DBA)
        )
        faint = sti_from_mtf(_flat_mtf(1.0), speech_band_dbspl=male_speech_band_levels_dbspl(20.0))
        assert faint.sti < loud.sti - 0.1

    def test_results_are_read_only(self) -> None:
        result = sti_from_mtf(
            _flat_mtf(0.5), speech_band_dbspl=male_speech_band_levels_dbspl(NORMAL_DBA)
        )
        assert result.mti.shape == (N_BANDS,)
        assert result.modulation_indices.shape == (N_BANDS, N_FREQS)
        with pytest.raises(ValueError, match="read-only"):
            result.mti[0] = 0.0


class TestModulationIndices:
    def test_any_number_of_modulation_frequencies_is_accepted(self) -> None:
        # STIPA uses 2 per band instead of 14 (IEC 60268-16 Annex B, TO VERIFY).
        m = np.full((N_BANDS, 2), 0.5)
        result = sti_from_mtf(m, speech_band_dbspl=male_speech_band_levels_dbspl(NORMAL_DBA))
        assert result.modulation_indices.shape == (N_BANDS, 2)

    def test_indices_alone_give_the_same_sti_as_the_full_calculation(self) -> None:
        full = sti_from_mtf(
            _flat_mtf(0.7), speech_band_dbspl=male_speech_band_levels_dbspl(NORMAL_DBA)
        )
        assert sti_from_modulation_indices(full.modulation_indices).sti == full.sti

    def test_perfect_indices_give_one(self) -> None:
        assert sti_from_modulation_indices(np.ones((N_BANDS, 2))).sti == pytest.approx(1.0)

    @pytest.mark.parametrize("shape", [(N_BANDS, 0), (6, 2), (N_BANDS,)])
    def test_index_shape_is_checked(self, shape: tuple[int, ...]) -> None:
        with pytest.raises(InvalidSignalError, match="modulation_indices"):
            sti_from_modulation_indices(np.full(shape, 0.5))


class TestStiIndirect:
    FS_HZ = 48_000.0

    def test_an_impulse_gives_one(self) -> None:
        # The band filters' own ringing (a few ms) costs under 0.001 at 12.5 Hz modulation.
        ir = np.zeros(48_000)
        ir[100] = 1.0
        result = sti_indirect(
            ir, fs_hz=self.FS_HZ, speech_band_dbspl=male_speech_band_levels_dbspl(NORMAL_DBA)
        )
        assert result.sti == pytest.approx(1.0, abs=0.001)

    @pytest.mark.parametrize("t60_s", [0.5, 1.0, 2.0])
    def test_exponential_decay_matches_the_analytic_sti(self, t60_s: float) -> None:
        # Over 20 realisations (task 2.2 prototype) the indirect STI scattered with sd 0.006
        # around a bias of at most +0.0035 from the STI of the analytic MTF. The mean of 8
        # realisations (sd ~0.002) lies within 0.01 of it with a wide margin.
        freqs = np.array(MODULATION_FREQS_HZ)
        m = 1.0 / np.sqrt(1.0 + (2.0 * np.pi * freqs * t60_s / DECAY_CONSTANT) ** 2)
        speech = male_speech_band_levels_dbspl(NORMAL_DBA)
        expected = sti_from_mtf(np.tile(m, (N_BANDS, 1)), speech_band_dbspl=speech).sti
        values = [
            sti_indirect(
                np.concatenate(
                    [
                        np.zeros(200),
                        exponential_noise_ir(
                            t60_s=t60_s,
                            fs_hz=self.FS_HZ,
                            length_s=2.5 * t60_s,
                            noise_floor_db=-80.0,
                            seed=seed,
                        ),
                    ]
                ),
                fs_hz=self.FS_HZ,
                speech_band_dbspl=speech,
            ).sti
            for seed in range(2, 10)
        ]
        assert float(np.mean(values)) == pytest.approx(expected, abs=0.01)

    def test_noise_left_in_the_response_is_cut_at_the_lundeby_point(self) -> None:
        # Decision S3: the noise tail of a measured IR is not counted as reverberation; the
        # background noise enters through noise_band_dbspl only. With a -25 dB floor (seeds 3-5,
        # task 2.2) the cut response stays within 0.005 of the clean one, while integrating the
        # whole response drops STI by 0.07; 0.01 and 0.05 separate the two cases.
        speech = male_speech_band_levels_dbspl(NORMAL_DBA)
        clean = exponential_noise_ir(
            t60_s=0.8, fs_hz=self.FS_HZ, length_s=2.0, noise_floor_db=-80.0, seed=3
        )
        noisy = exponential_noise_ir(
            t60_s=0.8, fs_hz=self.FS_HZ, length_s=2.0, noise_floor_db=-25.0, seed=3
        )
        reference = sti_indirect(clean, fs_hz=self.FS_HZ, speech_band_dbspl=speech).sti
        cut = sti_indirect(noisy, fs_hz=self.FS_HZ, speech_band_dbspl=speech).sti
        onset = find_onset(noisy)
        whole = sti_from_mtf(
            np.array(
                [
                    mtf_from_ir(
                        apply_band_filter(noisy, design_band_filter(band, fs_hz=self.FS_HZ))[
                            onset:
                        ],
                        fs_hz=self.FS_HZ,
                    )
                    for band in STI_BANDS
                ]
            ),
            speech_band_dbspl=speech,
        ).sti
        assert cut == pytest.approx(reference, abs=0.01)
        assert whole < reference - 0.05

    def test_background_noise_lowers_the_sti(self) -> None:
        speech = male_speech_band_levels_dbspl(NORMAL_DBA)
        ir = exponential_noise_ir(t60_s=0.8, fs_hz=self.FS_HZ, length_s=2.0, seed=4)
        quiet = sti_indirect(ir, fs_hz=self.FS_HZ, speech_band_dbspl=speech)
        noisy = sti_indirect(
            ir, fs_hz=self.FS_HZ, speech_band_dbspl=speech, noise_band_dbspl=speech
        )
        assert noisy.sti < quiet.sti - 0.1

    def test_a_band_too_short_for_lundeby_is_used_whole(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Only ResponseTooShortError means "no noise tail to remove"; then the whole band
        # response is used and the result equals the uncut analysis of a clean response.
        ir = exponential_noise_ir(t60_s=0.5, fs_hz=self.FS_HZ, length_s=1.0, seed=6)
        speech = male_speech_band_levels_dbspl(NORMAL_DBA)

        def too_short(*_args: object, **_kwargs: object) -> None:
            raise ResponseTooShortError("too short")

        monkeypatch.setattr("clarivo.dsp.sti.lundeby", too_short)
        whole = sti_indirect(ir, fs_hz=self.FS_HZ, speech_band_dbspl=speech)
        onset = find_onset(ir)
        expected = sti_from_mtf(
            np.array(
                [
                    mtf_from_ir(
                        apply_band_filter(ir, design_band_filter(b, fs_hz=self.FS_HZ))[onset:],
                        fs_hz=self.FS_HZ,
                    )
                    for b in STI_BANDS
                ]
            ),
            speech_band_dbspl=speech,
        )
        assert whole.sti == expected.sti

    def test_other_signal_errors_from_lundeby_are_not_swallowed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def broken(*_args: object, **_kwargs: object) -> None:
            raise InvalidSignalError("something else")

        monkeypatch.setattr("clarivo.dsp.sti.lundeby", broken)
        with pytest.raises(InvalidSignalError, match="something else"):
            sti_indirect(
                np.ones(4_800),
                fs_hz=self.FS_HZ,
                speech_band_dbspl=male_speech_band_levels_dbspl(NORMAL_DBA),
            )

    def test_a_response_without_decay_gives_a_reason(self) -> None:
        noise = np.random.default_rng(5).standard_normal(round(self.FS_HZ))
        with pytest.raises(InsufficientDynamicRangeError, match="Hz"):
            sti_indirect(
                noise, fs_hz=self.FS_HZ, speech_band_dbspl=male_speech_band_levels_dbspl(NORMAL_DBA)
            )

    def test_a_sample_rate_too_low_for_the_8_khz_band_is_refused(self) -> None:
        # The 8 kHz octave reaches 11.2 kHz, above 0.4 fs at 22.05 kHz (filter bank limit).
        ir = np.zeros(22_050)
        ir[10] = 1.0
        with pytest.raises(InvalidParameterError):
            sti_indirect(ir, fs_hz=22_050.0, speech_band_dbspl=male_speech_band_levels_dbspl(60.0))


class TestValidation:
    def test_inconsistent_weights_are_reported_not_clipped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A table typo that pushes STI above 1 must surface, not be hidden by clipping.
        monkeypatch.setattr("clarivo.dsp.sti.MALE_ALPHA", tuple(2.0 * a for a in MALE_ALPHA))
        with pytest.raises(InconsistentTableError, match="inconsistent"):
            sti_from_mtf(
                _flat_mtf(1.0), speech_band_dbspl=male_speech_band_levels_dbspl(NORMAL_DBA)
            )

    def test_mtf_shape_is_checked(self) -> None:
        with pytest.raises(InvalidSignalError, match="mtf"):
            sti_from_mtf(
                np.ones((6, N_FREQS)), speech_band_dbspl=male_speech_band_levels_dbspl(60.0)
            )

    @pytest.mark.parametrize("value", [-0.1, 1.1, math.nan])
    def test_mtf_values_must_lie_in_0_1(self, value: float) -> None:
        mtf = _flat_mtf(0.5)
        mtf[3, 4] = value
        with pytest.raises(InvalidSignalError, match="mtf"):
            sti_from_mtf(mtf, speech_band_dbspl=male_speech_band_levels_dbspl(60.0))

    def test_band_levels_need_seven_finite_values(self) -> None:
        with pytest.raises(InvalidSignalError, match="speech_band_dbspl"):
            sti_from_mtf(_flat_mtf(0.5), speech_band_dbspl=np.zeros(6))
        with pytest.raises(InvalidSignalError, match="noise_band_dbspl"):
            sti_from_mtf(
                _flat_mtf(0.5),
                speech_band_dbspl=male_speech_band_levels_dbspl(60.0),
                noise_band_dbspl=np.full(N_BANDS, math.inf),
            )

    def test_speech_level_must_be_finite(self) -> None:
        with pytest.raises(InvalidParameterError, match="level_dba"):
            male_speech_band_levels_dbspl(math.nan)
