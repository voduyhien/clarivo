"""Unit tests for the first arrival time and the polarity of the direct sound."""

import math

import numpy as np
import pytest
from numpy.typing import NDArray

from clarivo.dsp.arrival import Polarity, direct_polarity, first_arrival_s
from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from dsp_signals import bandlimited_pulse, white_noise

FS_HZ = 48_000.0
BAND_HZ = (50.0, 16_000.0)
N = 16_384
# The top of the envelope of a symmetric band-limited pulse is the pulse itself; parabolic
# interpolation is good to a fraction of a sample. One sample (21 µs, 7 mm of sound path) is far
# below what line check needs: speakers 0.5 m apart differ by about 1.5 ms.
ARRIVAL_TOLERANCE_S = 1.0 / FS_HZ


def _pulse(delay_samples: float, gain: float = 1.0) -> NDArray[np.float64]:
    pulse: NDArray[np.float64] = gain * bandlimited_pulse(N, delay_samples, FS_HZ, BAND_HZ)
    return pulse


class TestFirstArrival:
    @pytest.mark.parametrize("delay", [300.0, 1234.6, 5000.25])
    def test_finds_a_single_pulse(self, delay: float) -> None:
        assert first_arrival_s(_pulse(delay), fs_hz=FS_HZ) == pytest.approx(
            delay / FS_HZ, abs=ARRIVAL_TOLERANCE_S
        )

    def test_a_stronger_later_reflection_does_not_move_it(self) -> None:
        # Direct sound 6 dB below a reflection 4 ms later: the first arrival is still the direct.
        ir = _pulse(500.0, 0.5) + _pulse(500.0 + 0.004 * FS_HZ)
        assert first_arrival_s(ir, fs_hz=FS_HZ) == pytest.approx(
            500 / FS_HZ, abs=ARRIVAL_TOLERANCE_S
        )

    def test_a_weak_early_component_below_the_threshold_is_ignored(self) -> None:
        # 30 dB below the main pulse, so under the -20 dB threshold.
        ir = _pulse(200.0, 10 ** (-30 / 20)) + _pulse(800.0)
        assert first_arrival_s(ir, fs_hz=FS_HZ) == pytest.approx(
            800 / FS_HZ, abs=ARRIVAL_TOLERANCE_S
        )

    def test_a_lower_threshold_finds_the_weak_component(self) -> None:
        ir = _pulse(200.0, 10 ** (-30 / 20)) + _pulse(800.0)
        assert first_arrival_s(ir, fs_hz=FS_HZ, threshold_db=-40.0) == pytest.approx(
            200 / FS_HZ, abs=ARRIVAL_TOLERANCE_S
        )

    def test_noise_40_db_down_does_not_trigger_it(self) -> None:
        ir = _pulse(2000.0) + white_noise(N, rms=0.01, seed=3)
        assert first_arrival_s(ir, fs_hz=FS_HZ) == pytest.approx(
            2000 / FS_HZ, abs=ARRIVAL_TOLERANCE_S
        )

    def test_time_is_counted_from_time_zero(self) -> None:
        got = first_arrival_s(_pulse(1000.0), fs_hz=FS_HZ, time_zero_sample=400)
        assert got == pytest.approx(600 / FS_HZ, abs=ARRIVAL_TOLERANCE_S)

    def test_an_arrival_before_time_zero_is_negative(self) -> None:
        got = first_arrival_s(_pulse(300.0), fs_hz=FS_HZ, time_zero_sample=400)
        assert got == pytest.approx(-100 / FS_HZ, abs=ARRIVAL_TOLERANCE_S)

    @pytest.mark.parametrize("threshold_db", [0.0, 3.0, math.nan])
    def test_threshold_must_be_negative(self, threshold_db: float) -> None:
        with pytest.raises(InvalidParameterError):
            first_arrival_s(_pulse(300.0), fs_hz=FS_HZ, threshold_db=threshold_db)

    def test_silence_has_no_arrival(self) -> None:
        with pytest.raises(InvalidSignalError):
            first_arrival_s(np.zeros(N), fs_hz=FS_HZ)

    def test_two_dimensional_input_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError):
            first_arrival_s(np.zeros((N, 2)), fs_hz=FS_HZ)


class TestDirectPolarity:
    @pytest.mark.parametrize("sign", [1, -1])
    def test_sign_of_a_single_pulse(self, sign: int) -> None:
        polarity = direct_polarity(sign * _pulse(1000.0), fs_hz=FS_HZ)
        assert polarity.sign == sign

    def test_a_strong_opposite_reflection_after_the_window_does_not_flip_it(self) -> None:
        # Reflection twice as strong, inverted, 3 ms later: outside the direct-sound window.
        ir = _pulse(1000.0, 0.5) - _pulse(1000.0 + 0.003 * FS_HZ)
        assert direct_polarity(ir, fs_hz=FS_HZ).sign == 1

    def test_a_given_arrival_is_used(self) -> None:
        # The reflection is chosen explicitly as "direct": its sign is reported.
        ir = _pulse(1000.0, 0.5) - _pulse(1000.0 + 0.003 * FS_HZ)
        arrival_s = (1000.0 + 0.003 * FS_HZ) / FS_HZ
        assert direct_polarity(ir, fs_hz=FS_HZ, arrival_s=arrival_s).sign == -1

    def test_dominance_is_large_for_a_clean_pulse(self) -> None:
        # Band-passed at 200 Hz-2 kHz the pulse's main lobe stands well above its side lobes.
        polarity = direct_polarity(_pulse(1000.0), fs_hz=FS_HZ)
        assert polarity.dominance_db > 3.0

    def test_noise_alone_gives_a_small_dominance(self) -> None:
        polarity = direct_polarity(
            white_noise(N, rms=1.0, seed=1), fs_hz=FS_HZ, arrival_s=4000 / FS_HZ
        )
        assert abs(polarity.dominance_db) < 6.0

    def test_band_outside_nyquist_is_refused(self) -> None:
        with pytest.raises(InvalidParameterError):
            direct_polarity(_pulse(1000.0), fs_hz=FS_HZ, band_hz=(200.0, 30_000.0))

    def test_arrival_outside_the_ir_is_refused(self) -> None:
        with pytest.raises(InvalidParameterError):
            direct_polarity(_pulse(1000.0), fs_hz=FS_HZ, arrival_s=10.0)

    def test_polarity_value_checks_its_sign(self) -> None:
        with pytest.raises(InvalidParameterError):
            Polarity(sign=0, dominance_db=1.0)


class TestEdges:
    def test_an_arrival_on_the_first_sample(self) -> None:
        ir = np.zeros(N)
        ir[0] = 1.0
        assert first_arrival_s(ir, fs_hz=FS_HZ) == 0.0

    def test_a_silent_ir_has_no_polarity(self) -> None:
        with pytest.raises(InvalidSignalError):
            direct_polarity(np.zeros(N), fs_hz=FS_HZ, arrival_s=0.01)
