"""Unit tests for the first arrival time and the polarity of the direct sound."""

import math

import numpy as np
import pytest
from numpy.typing import NDArray

from clarivo.dsp.arrival import (
    Polarity,
    direct_polarity,
    direct_sound_level_db,
    first_arrival_s,
)
from clarivo.dsp.errors import (
    InsufficientDynamicRangeError,
    InvalidParameterError,
    InvalidSignalError,
)
from dsp_signals import bandlimited_pulse, white_noise

FS_HZ = 48_000.0
BAND_HZ = (50.0, 16_000.0)
N = 16_384
# The last 4096 samples hold no pulse (every pulse here is placed before sample 12 000).
NOISE_WINDOW_S = 4096 / FS_HZ
# The top of the envelope of a symmetric band-limited pulse is the pulse itself. One sample
# (21 µs, 7 mm of sound path) is far below what line check needs: speakers 0.5 m apart differ by
# about 1.5 ms.
ARRIVAL_TOLERANCE_S = 1.0 / FS_HZ
# The parabolic interpolation itself: measured worst error 0.007 sample on these pulses over 20
# fractional delays; without it the error reaches 0.5 sample.
INTERPOLATION_TOLERANCE_S = 0.1 / FS_HZ


def _pulse(delay_samples: float, gain: float = 1.0, n: int = N) -> NDArray[np.float64]:
    pulse: NDArray[np.float64] = gain * bandlimited_pulse(n, delay_samples, FS_HZ, BAND_HZ)
    return pulse


def _arrival(
    ir: NDArray[np.float64], *, time_zero_sample: int = 0, threshold_db: float = -20.0
) -> float:
    return first_arrival_s(
        ir,
        fs_hz=FS_HZ,
        noise_window_s=NOISE_WINDOW_S,
        time_zero_sample=time_zero_sample,
        threshold_db=threshold_db,
    )


class TestFirstArrival:
    @pytest.mark.parametrize("delay", [300.0, 1234.6, 5000.25])
    def test_finds_a_single_pulse(self, delay: float) -> None:
        assert _arrival(_pulse(delay)) == pytest.approx(delay / FS_HZ, abs=ARRIVAL_TOLERANCE_S)

    @pytest.mark.parametrize("fraction", [0.1, 0.25, 0.4, 0.5, 0.6, 0.75, 0.9])
    def test_interpolates_between_samples(self, fraction: float) -> None:
        delay = 2000.0 + fraction
        assert _arrival(_pulse(delay)) == pytest.approx(
            delay / FS_HZ, abs=INTERPOLATION_TOLERANCE_S
        )

    def test_a_stronger_later_reflection_does_not_move_it(self) -> None:
        # Direct sound 6 dB below a reflection 4 ms later: the first arrival is still the direct.
        ir = _pulse(500.0, 0.5) + _pulse(500.0 + 0.004 * FS_HZ)
        assert _arrival(ir) == pytest.approx(500 / FS_HZ, abs=ARRIVAL_TOLERANCE_S)

    def test_a_direct_sound_15_db_below_a_reflection_is_still_found(self) -> None:
        # Above the -20 dB threshold, so it counts; a -10 dB threshold would miss it.
        ir = _pulse(500.0, 10 ** (-15 / 20)) + _pulse(500.0 + 0.004 * FS_HZ)
        assert _arrival(ir) == pytest.approx(500 / FS_HZ, abs=ARRIVAL_TOLERANCE_S)

    def test_a_stronger_reflection_1_ms_later_is_outside_the_peak_window(self) -> None:
        # The top is looked for only 0.5 ms after the crossing, so a reflection 3 dB stronger
        # 1 ms later is not taken for the direct sound.
        ir = _pulse(500.0, 10 ** (-3 / 20)) + _pulse(500.0 + 0.001 * FS_HZ)
        assert _arrival(ir) == pytest.approx(500 / FS_HZ, abs=ARRIVAL_TOLERANCE_S)

    def test_a_weak_early_component_below_the_threshold_is_ignored(self) -> None:
        # 25 dB below the main pulse, so under the -20 dB threshold.
        ir = _pulse(200.0, 10 ** (-25 / 20)) + _pulse(800.0)
        assert _arrival(ir) == pytest.approx(800 / FS_HZ, abs=ARRIVAL_TOLERANCE_S)

    def test_the_default_threshold_is_20_db_below_the_peak(self) -> None:
        # 15 dB below a reflection counts by default; 25 dB below does not.
        found = _pulse(500.0, 10 ** (-15 / 20)) + _pulse(500.0 + 0.004 * FS_HZ)
        missed = _pulse(500.0, 10 ** (-25 / 20)) + _pulse(500.0 + 0.004 * FS_HZ)
        for ir, expected in ((found, 500.0), (missed, 500.0 + 0.004 * FS_HZ)):
            got = first_arrival_s(ir, fs_hz=FS_HZ, noise_window_s=NOISE_WINDOW_S)
            assert got == pytest.approx(expected / FS_HZ, abs=ARRIVAL_TOLERANCE_S)

    def test_a_lower_threshold_finds_the_weak_component(self) -> None:
        ir = _pulse(200.0, 10 ** (-30 / 20)) + _pulse(800.0)
        assert _arrival(ir, threshold_db=-40.0) == pytest.approx(
            200 / FS_HZ, abs=ARRIVAL_TOLERANCE_S
        )

    def test_time_is_counted_from_time_zero(self) -> None:
        got = _arrival(_pulse(1000.0), time_zero_sample=400)
        assert got == pytest.approx(600 / FS_HZ, abs=ARRIVAL_TOLERANCE_S)

    def test_an_arrival_before_time_zero_is_negative(self) -> None:
        got = _arrival(_pulse(300.0), time_zero_sample=400)
        assert got == pytest.approx(-100 / FS_HZ, abs=ARRIVAL_TOLERANCE_S)

    @pytest.mark.parametrize("threshold_db", [0.0, 3.0, math.nan])
    def test_threshold_must_be_negative(self, threshold_db: float) -> None:
        with pytest.raises(InvalidParameterError):
            _arrival(_pulse(300.0), threshold_db=threshold_db)

    @pytest.mark.parametrize("window_s", [0.0, -1.0, math.nan, 1.0])
    def test_noise_window_must_fit_in_the_ir(self, window_s: float) -> None:
        with pytest.raises(InvalidParameterError):
            first_arrival_s(_pulse(300.0), fs_hz=FS_HZ, noise_window_s=window_s)

    def test_silence_has_no_arrival(self) -> None:
        with pytest.raises(InvalidSignalError):
            _arrival(np.zeros(N))

    def test_two_dimensional_input_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError):
            _arrival(np.zeros((N, 2)))


class TestNoise:
    """An IR as line check sees it: pre-ringing window, the direct sound, then a noise tail."""

    TIME_ZERO = 7200  # pre-ringing window of a 3 s 20 Hz-20 kHz sweep (dsp.windowing)
    DIRECT = TIME_ZERO + 480  # 10 ms after time 0
    LENGTH = TIME_ZERO + 48_000  # 1 s causal part
    WINDOW_S = 0.5
    TRIALS = 50

    def _noisy(self, pnr_db: float, seed: int) -> NDArray[np.float64]:
        # PNR as in dsp.quality: peak² over mean noise²; the pulse's peak is 1.
        rms = 10 ** (-pnr_db / 20)
        noisy: NDArray[np.float64] = _pulse(self.DIRECT, n=self.LENGTH) + white_noise(
            self.LENGTH, rms=rms, seed=seed
        )
        return noisy

    @pytest.mark.parametrize("pnr_db", [25.0, 30.0, 40.0])
    def test_noise_peaks_are_never_taken_for_the_arrival(self, pnr_db: float) -> None:
        # Without the noise guard, every trial at 25 and 30 dB found a noise peak first
        # (task 2.6 review: 200 of 200 trials).
        expected_s = (self.DIRECT - self.TIME_ZERO) / FS_HZ
        for seed in range(self.TRIALS):
            got = first_arrival_s(
                self._noisy(pnr_db, seed),
                fs_hz=FS_HZ,
                noise_window_s=self.WINDOW_S,
                time_zero_sample=self.TIME_ZERO,
            )
            assert got == pytest.approx(expected_s, abs=ARRIVAL_TOLERANCE_S), seed

    @pytest.mark.parametrize("pnr_db", [20.0, 22.0])
    def test_near_the_noise_it_refuses_rather_than_guesses(self, pnr_db: float) -> None:
        # With a 6 dB margin, 2 of 200 trials at 20 dB took a noise peak (decisions doc); with
        # 8 dB none did: each trial either finds the pulse or reports too little range.
        expected_s = (self.DIRECT - self.TIME_ZERO) / FS_HZ
        for seed in range(self.TRIALS * 4):
            try:
                got = first_arrival_s(
                    self._noisy(pnr_db, seed),
                    fs_hz=FS_HZ,
                    noise_window_s=self.WINDOW_S,
                    time_zero_sample=self.TIME_ZERO,
                )
            except InsufficientDynamicRangeError:
                continue
            assert got == pytest.approx(expected_s, abs=ARRIVAL_TOLERANCE_S), seed

    def test_too_little_dynamic_range_is_reported(self) -> None:
        # At 15 dB PNR the noise envelope peaks above the pulse once the margin is added.
        with pytest.raises(InsufficientDynamicRangeError):
            first_arrival_s(
                self._noisy(15.0, 0),
                fs_hz=FS_HZ,
                noise_window_s=self.WINDOW_S,
                time_zero_sample=self.TIME_ZERO,
            )


class TestDirectPolarity:
    @pytest.mark.parametrize("sign", [1, -1])
    def test_sign_of_a_single_pulse(self, sign: int) -> None:
        polarity = direct_polarity(sign * _pulse(1000.0), fs_hz=FS_HZ, arrival_s=1000 / FS_HZ)
        assert polarity.sign == sign

    def test_a_strong_opposite_reflection_after_the_window_does_not_flip_it(self) -> None:
        # Reflection twice as strong, inverted, 3 ms later: outside the direct-sound window.
        ir = _pulse(1000.0, 0.5) - _pulse(1000.0 + 0.003 * FS_HZ)
        assert direct_polarity(ir, fs_hz=FS_HZ, arrival_s=1000 / FS_HZ).sign == 1

    def test_the_given_arrival_is_used(self) -> None:
        ir = _pulse(1000.0, 0.5) - _pulse(1000.0 + 0.003 * FS_HZ)
        arrival_s = (1000.0 + 0.003 * FS_HZ) / FS_HZ
        assert direct_polarity(ir, fs_hz=FS_HZ, arrival_s=arrival_s).sign == -1

    def test_the_band_pass_keeps_low_frequency_ringing_from_deciding(self) -> None:
        # A positive pulse riding on a strong negative 40 Hz half-wave: unfiltered, the
        # largest excursion around the arrival is negative; in the 200 Hz-2 kHz band the pulse
        # decides.
        t = (np.arange(N) - 1000.0) / FS_HZ
        ringing = -3.0 * np.cos(2 * np.pi * 40.0 * t) * (np.abs(t) < 1 / 80)
        ir = _pulse(1000.0) + ringing
        assert float(np.min(ir[990:1050])) < -float(np.max(ir[990:1050]))
        assert direct_polarity(ir, fs_hz=FS_HZ, arrival_s=1000 / FS_HZ).sign == 1

    def test_dominance_is_large_for_a_clean_pulse(self) -> None:
        # Band-passed at 200 Hz-2 kHz the pulse's main lobe stands well above its side lobes
        # (measured: 11.1 dB); 6 dB keeps a clear margin below that.
        polarity = direct_polarity(_pulse(1000.0), fs_hz=FS_HZ, arrival_s=1000 / FS_HZ)
        assert polarity.dominance_db > 6.0

    def test_band_outside_nyquist_is_refused(self) -> None:
        with pytest.raises(InvalidParameterError):
            direct_polarity(_pulse(1000.0), fs_hz=FS_HZ, arrival_s=0.02, band_hz=(200.0, 30_000.0))

    def test_arrival_outside_the_ir_is_refused(self) -> None:
        with pytest.raises(InvalidParameterError):
            direct_polarity(_pulse(1000.0), fs_hz=FS_HZ, arrival_s=10.0)

    def test_a_silent_ir_has_no_polarity(self) -> None:
        with pytest.raises(InvalidSignalError):
            direct_polarity(np.zeros(N), fs_hz=FS_HZ, arrival_s=0.01)

    def test_polarity_value_checks_its_sign(self) -> None:
        with pytest.raises(InvalidParameterError):
            Polarity(sign=0, dominance_db=1.0)


class TestDirectLevel:
    def test_a_louder_pulse_is_louder_by_its_gain(self) -> None:
        quiet = direct_sound_level_db(_pulse(1000.0, 0.25), fs_hz=FS_HZ, arrival_s=1000 / FS_HZ)
        loud = direct_sound_level_db(_pulse(1000.0), fs_hz=FS_HZ, arrival_s=1000 / FS_HZ)
        assert loud - quiet == pytest.approx(20 * math.log10(4), abs=1e-9)

    def test_a_reflection_after_the_window_does_not_count(self) -> None:
        alone = direct_sound_level_db(_pulse(1000.0), fs_hz=FS_HZ, arrival_s=1000 / FS_HZ)
        ir = _pulse(1000.0) + _pulse(1000.0 + 0.004 * FS_HZ)
        with_reflection = direct_sound_level_db(ir, fs_hz=FS_HZ, arrival_s=1000 / FS_HZ)
        # The reflection's band-passed tail leaks into the window a little: under 0.1 dB.
        assert with_reflection == pytest.approx(alone, abs=0.1)

    def test_silence_has_no_level(self) -> None:
        assert direct_sound_level_db(np.zeros(N), fs_hz=FS_HZ, arrival_s=0.01) == -math.inf

    def test_arrival_outside_the_ir_is_refused(self) -> None:
        with pytest.raises(InvalidParameterError):
            direct_sound_level_db(_pulse(1000.0), fs_hz=FS_HZ, arrival_s=-1.0)
