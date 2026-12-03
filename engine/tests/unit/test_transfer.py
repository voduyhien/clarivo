"""Unit tests for the regularised two-channel transfer function (Kirkeby & Nelson 1999)."""

import math

import numpy as np
import pytest

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.sweep import ExponentialSweep, generate_sweep
from clarivo.dsp.transfer import (
    DEFAULT_IN_BAND_REGULARISATION_DB,
    DEFAULT_OUT_OF_BAND_REGULARISATION_DB,
    DEFAULT_TRANSITION_OCTAVES,
    Regularisation,
    TransferFunction,
    impulse_response,
    regularisation_weights,
    transfer_function,
)
from dsp_signals import in_band_error_db, synthetic_room_ir, white_noise

FS_HZ = 48_000.0
SPEC = ExponentialSweep(f_start_hz=50.0, f_end_hz=16_000.0, duration_s=1.0, fs_hz=FS_HZ)
REG = Regularisation(band_hz=(SPEC.f_start_hz, SPEC.f_end_hz))
CHECK_BAND_HZ = (2.0 * SPEC.f_start_hz, SPEC.f_end_hz / 2.0)
TAIL_S = 0.5


def _reference() -> np.ndarray:
    """Loopback: the sweep followed by silence while the room decays."""
    return np.concatenate([generate_sweep(SPEC), np.zeros(round(TAIL_S * FS_HZ))])


def _measure(reference: np.ndarray, h: np.ndarray, snr_db: float, seed: int) -> np.ndarray:
    clean = np.convolve(reference, h)[: len(reference)]
    sweep_rms = float(np.sqrt(np.mean(generate_sweep(SPEC) ** 2)))
    return clean + white_noise(len(clean), rms=sweep_rms * 10.0 ** (-snr_db / 20.0), seed=seed)


def _comb(delay: int, reflection_delay: int, reflection_gain: float) -> np.ndarray:
    """Direct impulse plus one reflection: |H| stays within 1 ± gain, so no deep notches."""
    h = np.zeros(reflection_delay + 1)
    h[delay] = 1.0
    h[reflection_delay] += reflection_gain
    return h


class TestDefaults:
    def test_proposed_values(self) -> None:
        # PENDING-DECISION(task-1.1, Q3): change only when Hiển decides.
        assert DEFAULT_IN_BAND_REGULARISATION_DB == -60.0
        assert DEFAULT_OUT_OF_BAND_REGULARISATION_DB == 0.0
        assert pytest.approx(1.0 / 3.0) == DEFAULT_TRANSITION_OCTAVES


class TestRegularisation:
    @pytest.mark.parametrize(
        "kwargs",
        [
            {"band_hz": (0.0, 1000.0)},
            {"band_hz": (1000.0, 100.0)},
            {"band_hz": (100.0, math.inf)},
            {"band_hz": (100.0, 1000.0), "transition_octaves": -0.1},
            {"band_hz": (100.0, 1000.0), "in_band_db": 0.0, "out_of_band_db": -60.0},
            {"band_hz": (100.0, 1000.0), "in_band_db": math.nan},
        ],
    )
    def test_invalid_settings_are_rejected(self, kwargs: dict[str, object]) -> None:
        with pytest.raises(InvalidParameterError):
            Regularisation(**kwargs)  # type: ignore[arg-type]

    def test_weights_are_low_in_band_high_outside_with_smooth_transition(self) -> None:
        reg = Regularisation(band_hz=(100.0, 1000.0))
        freqs = np.array([0.0, 50.0, 80.0, 100.0, 500.0, 1000.0, 1100.0, 1260.0, 5000.0])

        weights_db = 10.0 * np.log10(regularisation_weights(freqs, reg))

        assert weights_db[3:6] == pytest.approx([-60.0] * 3)  # band edges are in band
        assert weights_db[[0, 1, 8]] == pytest.approx([0.0] * 3)
        # 1/3 octave above 1000 Hz is 1259.92 Hz, so 1260 Hz is fully out of band: exactly 0 dB.
        assert weights_db[7] == pytest.approx(0.0, abs=1e-12)
        # Inside the transition: strictly between the two levels.
        assert -60.0 < weights_db[2] < 0.0
        assert -60.0 < weights_db[6] < 0.0

    def test_zero_transition_is_a_step_at_the_band_edges(self) -> None:
        reg = Regularisation(band_hz=(100.0, 1000.0), transition_octaves=0.0)
        freqs = np.array([99.9, 100.0, 1000.0, 1000.1])

        weights_db = 10.0 * np.log10(regularisation_weights(freqs, reg))

        assert weights_db == pytest.approx([0.0, -60.0, -60.0, 0.0])


class TestTransferFunction:
    @pytest.mark.parametrize("fs_hz", [0.0, -48_000.0, math.nan, math.inf])
    def test_invalid_sample_rate_is_rejected(self, fs_hz: float) -> None:
        reference = _reference()
        with pytest.raises(InvalidParameterError):
            transfer_function(reference, reference, fs_hz, REG)

    def test_matches_known_comb_in_magnitude_and_phase(self) -> None:
        h = _comb(delay=100, reflection_delay=340, reflection_gain=0.5)
        reference = _reference()

        tf = transfer_function(_measure(reference, h, 60.0, seed=1), reference, FS_HZ, REG)

        truth = np.fft.rfft(h, len(reference))
        band = (tf.freqs_hz >= CHECK_BAND_HZ[0]) & (tf.freqs_hz <= CHECK_BAND_HZ[1])
        estimate = tf.values[band, 0]
        magnitude_error_db = np.abs(20.0 * np.log10(np.abs(estimate) / np.abs(truth[band])))
        phase_error_deg = np.degrees(np.abs(np.angle(estimate / truth[band])))
        # Measured 0.056 dB and 0.36 degrees worst bin, from the -60 dB noise in the bins where
        # the pink sweep is weakest (8 kHz). 0.1 dB and 1 degree per bin leave margin; a wrong
        # conjugate, sign or delay convention fails by tens of degrees.
        assert np.max(magnitude_error_db) < 0.1
        assert np.max(phase_error_deg) < 1.0

    def test_recovers_room_ir(self) -> None:
        h = synthetic_room_ir(
            fs_hz=FS_HZ, rt60_s=0.3, length_s=0.4, direct_delay_samples=200, seed=5
        )
        reference = _reference()

        tf = transfer_function(_measure(reference, h, 60.0, seed=2), reference, FS_HZ, REG)

        error_db = in_band_error_db(impulse_response(tf)[: len(h), 0], h, FS_HZ, CHECK_BAND_HZ)
        # Measured -52.3 dB; -45 dB leaves margin. Circular wrap or a missing tail exceeds -20 dB.
        assert error_db < -45.0

    def test_scaling_the_stimulus_leaves_h_unchanged(self) -> None:
        # A louder sweep scales both channels; H is a ratio, and epsilon is relative to max|X|^2.
        h = _comb(delay=100, reflection_delay=340, reflection_gain=0.5)
        reference = _reference()
        measured = _measure(reference, h, 60.0, seed=1)

        tf = transfer_function(measured, reference, FS_HZ, REG)
        tf_loud = transfer_function(10.0 * measured, 10.0 * reference, FS_HZ, REG)

        # Exact up to rounding of a few FFT operations.
        np.testing.assert_allclose(tf_loud.values, tf.values, rtol=1e-9, atol=1e-12)

    def test_out_of_band_noise_is_not_amplified(self) -> None:
        # Stimulus only covers 200 Hz - 2 kHz; outside, the measured channel is mostly noise.
        spec = ExponentialSweep(f_start_hz=200.0, f_end_hz=2_000.0, duration_s=1.0, fs_hz=FS_HZ)
        reference = np.concatenate([generate_sweep(spec), np.zeros(round(TAIL_S * FS_HZ))])
        measured = reference + white_noise(len(reference), rms=0.01, seed=4)
        reg = Regularisation(band_hz=(200.0, 2_000.0))

        tf = transfer_function(measured, reference, FS_HZ, reg)

        out_of_band = (tf.freqs_hz < 200.0 / 2.0) | (tf.freqs_hz > 2_000.0 * 2.0)
        # Measured 8e-7 with the default regularisation, 0.81 with eps at -60 dB everywhere (noise
        # divided by an almost silent stimulus). 1e-3 separates the two by orders of magnitude.
        assert np.max(np.abs(tf.values[out_of_band, 0])) < 1e-3

    def test_multichannel_shape_and_per_channel_equality(self) -> None:
        reference = _reference()
        channels = [
            _measure(reference, _comb(100 + 10 * i, 300 + 20 * i, 0.3), 60.0, seed=i)
            for i in range(3)
        ]
        measured = np.stack(channels, axis=1)

        tf = transfer_function(measured, reference, FS_HZ, REG)

        n_freqs = len(reference) // 2 + 1
        assert tf.values.shape == (n_freqs, 3)
        assert tf.freqs_hz.shape == (n_freqs,)
        assert tf.fs_hz == FS_HZ
        assert tf.n_fft == len(reference)
        for i, channel in enumerate(channels):
            single = transfer_function(channel, reference, FS_HZ, REG)
            np.testing.assert_allclose(tf.values[:, i], single.values[:, 0], rtol=1e-12)

    def test_impulse_response_shape_and_peak(self) -> None:
        h = _comb(delay=100, reflection_delay=340, reflection_gain=0.5)
        reference = _reference()
        tf = transfer_function(_measure(reference, h, 60.0, seed=1), reference, FS_HZ, REG)

        ir = impulse_response(tf)

        assert ir.shape == (len(reference), 1)
        assert int(np.argmax(np.abs(ir[:, 0]))) == 100

    @pytest.mark.parametrize(
        ("measured", "reference"),
        [
            (np.zeros(100), np.zeros(99)),
            (np.zeros((100, 2)), np.zeros(99)),
            (np.zeros(0), np.zeros(0)),
            (np.zeros((10, 2, 2)), np.zeros(10)),
            (np.zeros(10), np.zeros((10, 1))),
            (np.full(10, np.nan), np.ones(10)),
            (np.ones(10), np.full(10, np.inf)),
        ],
    )
    def test_invalid_signals_are_rejected(
        self, measured: np.ndarray, reference: np.ndarray
    ) -> None:
        with pytest.raises(InvalidSignalError):
            transfer_function(measured, reference, FS_HZ, REG)

    def test_band_above_nyquist_is_rejected(self) -> None:
        reference = _reference()
        with pytest.raises(InvalidParameterError):
            transfer_function(reference, reference, 16_000.0, REG)

    def test_silent_reference_is_rejected(self) -> None:
        with pytest.raises(InvalidSignalError, match="silent"):
            transfer_function(np.ones(100), np.zeros(100), FS_HZ, REG)


class TestTransferFunctionContainer:
    def test_multichannel_impulse_response(self) -> None:
        reference = _reference()
        delays = [100, 250]
        measured = np.stack(
            [_measure(reference, _comb(d, d + 200, 0.3), 60.0, seed=d) for d in delays], axis=1
        )

        ir = impulse_response(transfer_function(measured, reference, FS_HZ, REG))

        assert ir.shape == (len(reference), 2)
        assert [int(np.argmax(np.abs(ir[:, i]))) for i in range(2)] == delays

    def test_values_are_read_only(self) -> None:
        reference = _reference()
        tf = transfer_function(reference, reference, FS_HZ, REG)
        with pytest.raises(ValueError, match="read-only"):
            tf.values[0, 0] = 0.0

    @pytest.mark.parametrize(
        ("n_freqs", "values_shape", "fs_hz", "n_fft"),
        [
            (5, (5,), 48_000.0, 8),  # values not 2-D
            (5, (4, 1), 48_000.0, 8),  # rows do not match the frequency axis
            (5, (5, 1), 48_000.0, 10),  # n_fft // 2 + 1 != n_freqs
            (5, (5, 1), 0.0, 8),  # invalid sample rate
        ],
    )
    def test_inconsistent_container_is_rejected(
        self, n_freqs: int, values_shape: tuple[int, ...], fs_hz: float, n_fft: int
    ) -> None:
        with pytest.raises((InvalidSignalError, InvalidParameterError)):
            TransferFunction(
                freqs_hz=np.zeros(n_freqs),
                values=np.zeros(values_shape, dtype=np.complex128),
                fs_hz=fs_hz,
                n_fft=n_fft,
            )
