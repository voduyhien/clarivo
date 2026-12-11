"""Talker reference R: time window, normalisation of D and M, A-weighted sweep level (task 2.6)."""

import math

import numpy as np
import pytest
from numpy.typing import NDArray

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.reference import (
    FADE_IN_S,
    FADE_OUT_S,
    MAX_WINDOW_AFTER_ARRIVAL_S,
    MIN_WINDOW_AFTER_ARRIVAL_S,
    WINDOW_BEFORE_ARRIVAL_S,
    normalise_by_reference,
    reference_window_s,
    sweep_leq_db,
    window_direct_sound,
)
from clarivo.dsp.sweep import ExponentialSweep, generate_sweep
from clarivo.dsp.transfer import Regularisation
from clarivo.dsp.weighting import a_weighting_db
from clarivo.dsp.windowing import LinearIr

FS_HZ = 48_000.0
N = 8192
ZERO = 512
BAND_HZ = (125.0, 8_000.0)
# Exact arithmetic on window values; float64 rounding only.
EXACT = 1e-12


def _flat(freqs_hz: NDArray[np.float64]) -> NDArray[np.float64]:
    return np.zeros_like(freqs_hz)


class TestReferenceWindow:
    def test_the_window_ends_half_a_millisecond_before_the_reflection(self) -> None:
        # L15: a floor reflection 4.7 ms after the direct sound.
        assert reference_window_s(4.7e-3) == pytest.approx(4.2e-3, abs=EXACT)

    def test_the_window_is_kept_within_2_and_5_ms(self) -> None:
        assert reference_window_s(1.0e-3) == MIN_WINDOW_AFTER_ARRIVAL_S
        assert reference_window_s(20e-3) == MAX_WINDOW_AFTER_ARRIVAL_S
        assert (MIN_WINDOW_AFTER_ARRIVAL_S, MAX_WINDOW_AFTER_ARRIVAL_S) == (2e-3, 5e-3)

    def test_a_negative_delay_is_refused(self) -> None:
        with pytest.raises(InvalidParameterError):
            reference_window_s(-1e-3)

    def test_the_direct_sound_is_kept_and_the_reflection_removed(self) -> None:
        ir = np.zeros(N)
        arrival = ZERO + 150
        ir[arrival] = 1.0
        ir[arrival + round(4.7e-3 * FS_HZ)] = 0.5  # the floor reflection
        ir[ZERO + 10] = 0.1  # before the window

        windowed = window_direct_sound(
            ir,
            fs_hz=FS_HZ,
            time_zero_sample=ZERO,
            arrival_s=150 / FS_HZ,
            length_after_arrival_s=4.2e-3,
        )

        assert windowed[arrival] == 1.0
        assert np.count_nonzero(windowed) == 1

    def test_both_ends_are_half_hann_tapers(self) -> None:
        arrival_s = 200 / FS_HZ
        windowed = window_direct_sound(
            np.ones(N),
            fs_hz=FS_HZ,
            time_zero_sample=ZERO,
            arrival_s=arrival_s,
            length_after_arrival_s=3e-3,
        )
        start = ZERO + 200 - round(WINDOW_BEFORE_ARRIVAL_S * FS_HZ)
        end = ZERO + 200 + round(3e-3 * FS_HZ)
        n_in, n_out = round(FADE_IN_S * FS_HZ), round(FADE_OUT_S * FS_HZ)

        assert np.all(windowed[:start] == 0.0)
        assert np.all(windowed[end:] == 0.0)
        assert np.all(windowed[start + n_in : end - n_out] == 1.0)
        rise = windowed[start : start + n_in]
        assert np.all(np.diff(rise) > 0.0)
        assert rise[0] == pytest.approx(0.0, abs=EXACT)
        fall = windowed[end - n_out : end]
        assert np.all(np.diff(fall) < 0.0)
        # Half-Hann: from 0 to nearly 1 and back to nearly 0, one sample short of each end.
        assert rise[-1] > 0.9
        assert fall[0] > 0.9
        assert fall[-1] < 0.1

    def test_a_window_outside_the_ir_is_refused(self) -> None:
        with pytest.raises(InvalidParameterError):
            window_direct_sound(
                np.ones(N),
                fs_hz=FS_HZ,
                time_zero_sample=ZERO,
                arrival_s=N / FS_HZ,
                length_after_arrival_s=3e-3,
            )

    def test_a_2_d_ir_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError):
            window_direct_sound(
                np.ones((N, 2)),
                fs_hz=FS_HZ,
                time_zero_sample=ZERO,
                arrival_s=0.01,
                length_after_arrival_s=3e-3,
            )


def _driver(n: int, delay_samples: float) -> NDArray[np.float64]:
    """A small loudspeaker's response: flat 200 Hz-6 kHz, Hann edges to 100 Hz and 12 kHz, delayed.

    Not peak-normalised, so two delays give exactly the same magnitude.
    """
    freqs = np.fft.rfftfreq(n, d=1.0 / FS_HZ)
    window = np.zeros_like(freqs)
    rising = (freqs >= 100.0) & (freqs < 200.0)
    window[rising] = np.sin(0.5 * np.pi * np.log2(freqs[rising] / 100.0)) ** 2
    window[(freqs >= 200.0) & (freqs <= 6_000.0)] = 1.0
    falling = (freqs > 6_000.0) & (freqs <= 12_000.0)
    window[falling] = np.cos(0.5 * np.pi * np.log2(freqs[falling] / 6_000.0)) ** 2
    spectrum = window * np.exp(-2j * np.pi * freqs * delay_samples / FS_HZ)
    spectrum[-1] = spectrum[-1].real
    pulse: NDArray[np.float64] = np.fft.irfft(spectrum, n)
    return pulse


def _ir(*columns: NDArray[np.float64]) -> LinearIr:
    return LinearIr(np.stack(columns, axis=1), time_zero_sample=ZERO, fs_hz=FS_HZ)


class TestNormalisation:
    CHAIN_S = 0.004  # Tesira, amplifier, DVS: removed
    ONE_METRE_S = 1.0 / 343.0  # kept (V8, L8)
    PATH_S = 0.012  # talker -> seat, 4.1 m
    PATH_GAIN = 0.25  # 1 m / 4 m

    def _measured(self) -> tuple[LinearIr, LinearIr]:
        reference = _driver(N, ZERO + (self.CHAIN_S + self.ONE_METRE_S) * FS_HZ)
        path = self.PATH_GAIN * _driver(N, ZERO + (self.CHAIN_S + self.PATH_S) * FS_HZ)
        return _ir(path, 0.5 * path), _ir(reference)

    def _in_band(self, ir: LinearIr) -> tuple[NDArray[np.float64], NDArray[np.complex128]]:
        causal = np.roll(ir.samples, -ir.time_zero_sample, axis=0)
        spectrum = np.fft.rfft(causal, axis=0)
        freqs = np.fft.rfftfreq(causal.shape[0], 1.0 / FS_HZ)
        # Well inside the 125 Hz-8 kHz band, away from the 1/3-octave transitions.
        inside = (freqs >= 200.0) & (freqs <= 6_000.0)
        return freqs[inside], spectrum[inside]

    def test_the_path_is_left_with_its_gain_and_acoustic_delay(self) -> None:
        measured, reference = self._measured()

        normalised = normalise_by_reference(
            measured,
            reference,
            keep_delay_s=self.ONE_METRE_S,
            gain_correction_db=0.0,
            regularisation=Regularisation(band_hz=BAND_HZ),
        )

        assert normalised.time_zero_sample == ZERO
        freqs, values = self._in_band(normalised)
        expected = self.PATH_GAIN * np.exp(-2j * np.pi * freqs * self.PATH_S)
        # The driver is within 30 dB of its peak here, so the -60 dB regularisation biases the
        # level by under 0.01 dB (dsp.transfer): 0.2 % in amplitude.
        assert values[:, 0] == pytest.approx(expected, rel=2e-3)
        assert values[:, 1] == pytest.approx(0.5 * expected, rel=2e-3)

    def test_a_gain_correction_scales_the_result(self) -> None:
        measured, reference = self._measured()
        regularisation = Regularisation(band_hz=BAND_HZ)

        plain = normalise_by_reference(
            measured,
            reference,
            keep_delay_s=0.0,
            gain_correction_db=0.0,
            regularisation=regularisation,
        )
        corrected = normalise_by_reference(
            measured,
            reference,
            keep_delay_s=0.0,
            gain_correction_db=6.0,
            regularisation=regularisation,
        )

        ratio = 10.0 ** (6.0 / 20.0)
        assert corrected.samples == pytest.approx(ratio * plain.samples, abs=1e-12)

    def test_a_shorter_reference_is_padded(self) -> None:
        measured, reference = self._measured()
        short = LinearIr(reference.samples[: N // 2], time_zero_sample=ZERO, fs_hz=FS_HZ)

        normalised = normalise_by_reference(
            measured,
            short,
            keep_delay_s=self.ONE_METRE_S,
            gain_correction_db=0.0,
            regularisation=Regularisation(band_hz=BAND_HZ),
        )

        assert normalised.samples.shape == measured.samples.shape

    @pytest.mark.parametrize(
        ("zero", "fs_hz", "columns"),
        [(ZERO + 1, FS_HZ, 1), (ZERO, 44_100.0, 1), (ZERO, FS_HZ, 2)],
    )
    def test_a_mismatched_reference_is_refused(self, zero: int, fs_hz: float, columns: int) -> None:
        measured, _ = self._measured()
        reference = LinearIr(np.ones((N, columns)), time_zero_sample=zero, fs_hz=fs_hz)

        with pytest.raises(InvalidSignalError):
            normalise_by_reference(
                measured,
                reference,
                keep_delay_s=0.0,
                gain_correction_db=0.0,
                regularisation=Regularisation(band_hz=BAND_HZ),
            )

    def test_a_reference_longer_than_the_path_is_refused_if_it_holds_sound_there(self) -> None:
        measured, _ = self._measured()
        long = np.zeros((2 * N, 1))
        long[N + 10, 0] = 1.0

        with pytest.raises(InvalidSignalError):
            normalise_by_reference(
                measured,
                LinearIr(long, ZERO, FS_HZ),
                keep_delay_s=0.0,
                gain_correction_db=0.0,
                regularisation=Regularisation(band_hz=BAND_HZ),
            )

    def test_a_negative_kept_delay_is_refused(self) -> None:
        measured, reference = self._measured()

        with pytest.raises(InvalidParameterError):
            normalise_by_reference(
                measured,
                reference,
                keep_delay_s=-1e-3,
                gain_correction_db=0.0,
                regularisation=Regularisation(band_hz=BAND_HZ),
            )


class TestSweepLevel:
    def _unit(self, n: int = 64) -> NDArray[np.float64]:
        reference = np.zeros(n)
        reference[0] = 1.0
        return reference

    def test_through_a_unit_impulse_unweighted_it_is_the_sweep_s_own_level(self) -> None:
        sweep = ExponentialSweep(20.0, 20_000.0, 1.0, FS_HZ)
        stimulus = generate_sweep(sweep)
        expected = 10.0 * math.log10(float(np.mean(stimulus**2)))

        # Parseval in the FFT; float64 rounding only.
        assert sweep_leq_db(self._unit(), sweep, _flat) == pytest.approx(expected, abs=1e-9)
        # A full-scale sweep reads about -3 dB, like a full-scale sine (MicCalibration).
        assert expected == pytest.approx(-3.0, abs=0.2)

    def test_the_level_scales_with_the_reference(self) -> None:
        sweep = ExponentialSweep(20.0, 20_000.0, 1.0, FS_HZ)
        half = 0.5 * self._unit()

        difference = sweep_leq_db(half, sweep, _flat) - sweep_leq_db(self._unit(), sweep, _flat)

        assert difference == pytest.approx(-6.0206, abs=1e-3)

    def test_a_weighting_leaves_a_sweep_around_1_khz_unchanged(self) -> None:
        # A(f) is within 0.3 dB of 0 between 900 Hz and 1.1 kHz (IEC 61672-1 Table 3).
        sweep = ExponentialSweep(900.0, 1_100.0, 1.0, FS_HZ)

        weighted = sweep_leq_db(self._unit(), sweep, a_weighting_db)

        assert weighted == pytest.approx(sweep_leq_db(self._unit(), sweep, _flat), abs=0.3)

    def test_a_weighting_lowers_a_bass_sweep_by_its_100_to_200_hz_range(self) -> None:
        # A(100 Hz) = -19.1 dB, A(200 Hz) = -10.9 dB (IEC 61672-1 Table 3).
        sweep = ExponentialSweep(100.0, 200.0, 1.0, FS_HZ)

        drop = sweep_leq_db(self._unit(), sweep, _flat) - sweep_leq_db(
            self._unit(), sweep, a_weighting_db
        )

        assert 10.9 < drop < 19.1

    def test_an_empty_reference_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError):
            sweep_leq_db(np.zeros(0), ExponentialSweep(20.0, 20_000.0, 1.0, FS_HZ), _flat)
