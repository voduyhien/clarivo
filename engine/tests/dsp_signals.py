"""Synthetic signals with known answers for DSP tests (CLAUDE.md §5); random parts are seeded."""

import numpy as np
from numpy.typing import NDArray


def fractional_delay(signal: NDArray[np.float64], delay_samples: float) -> NDArray[np.float64]:
    """Delay a signal by a fractional number of samples, exactly, in the frequency domain.

    The signal is zero-padded by ``ceil(delay) + 1`` samples so the delay never wraps around. An
    exact fractional delay ``exp(-j·2·pi·f·tau)`` is ideal only for band-limited content; inputs
    here are band-limited (sweeps, filtered pulses) or the test compares in band only.

    Returns:
        ``len(signal) + ceil(delay_samples) + 1`` samples.
    """
    n_out = len(signal) + int(np.ceil(delay_samples)) + 1
    spectrum = np.fft.rfft(signal, n_out)
    k = np.arange(len(spectrum))
    shifted = spectrum * np.exp(-2j * np.pi * k * delay_samples / n_out)
    if n_out % 2 == 0:
        # The Nyquist bin of a real signal must stay real; a fractional delay would make it complex.
        shifted[-1] = shifted[-1].real
    delayed: NDArray[np.float64] = np.fft.irfft(shifted, n_out)
    return delayed


def synthetic_room_ir(
    *, fs_hz: float, rt60_s: float, length_s: float, direct_delay_samples: int, seed: int
) -> NDArray[np.float64]:
    """Unit direct impulse followed by an exponentially decaying noise tail with a known RT60.

    The tail starts 2 ms after the direct sound at -10 dB re the direct impulse and decays by
    60 dB in ``rt60_s`` (amplitude envelope ``10^(-3·t/rt60)``).
    """
    rng = np.random.default_rng(seed)
    n = round(length_s * fs_hz)
    ir = np.zeros(n)
    ir[direct_delay_samples] = 1.0
    tail_start = direct_delay_samples + round(0.002 * fs_hz)
    t_s = np.arange(n - tail_start) / fs_hz
    envelope = 10.0 ** (-3.0 * t_s / rt60_s)
    ir[tail_start:] += 0.316 * envelope * rng.standard_normal(n - tail_start)
    return ir


def white_noise(n_samples: int, rms: float, seed: int) -> NDArray[np.float64]:
    """Gaussian white noise with a given RMS."""
    noise: NDArray[np.float64] = rms * np.random.default_rng(seed).standard_normal(n_samples)
    return noise


def in_band_error_db(
    estimate: NDArray[np.float64],
    truth: NDArray[np.float64],
    fs_hz: float,
    band_hz: tuple[float, float],
) -> float:
    """Energy of ``estimate - truth`` relative to ``truth``, over a frequency band, in dB."""
    n = max(len(estimate), len(truth))
    freqs = np.fft.rfftfreq(n, d=1.0 / fs_hz)
    band = (freqs >= band_hz[0]) & (freqs <= band_hz[1])
    est = np.fft.rfft(estimate, n)[band]
    ref = np.fft.rfft(truth, n)[band]
    return float(10.0 * np.log10(np.sum(np.abs(est - ref) ** 2) / np.sum(np.abs(ref) ** 2)))
