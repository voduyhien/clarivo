"""Synthetic signals with known answers for DSP tests (CLAUDE.md §5); random parts are seeded."""

import numpy as np
from numpy.typing import NDArray
from scipy.signal import fftconvolve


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
    *,
    fs_hz: float,
    rt60_s: float,
    length_s: float,
    direct_delay_samples: int,
    seed: int,
    tail_level_db: float = -10.0,
) -> NDArray[np.float64]:
    """Unit direct impulse followed by an exponentially decaying noise tail with a known RT60.

    The tail starts 2 ms after the direct sound with an RMS of ``tail_level_db`` re the direct
    impulse and decays by 60 dB in ``rt60_s`` (amplitude envelope ``10^(-3·t/rt60)``). Its
    largest *sample* is several times its RMS: at -10 dB some tail samples exceed the direct one.
    """
    rng = np.random.default_rng(seed)
    n = round(length_s * fs_hz)
    ir = np.zeros(n)
    ir[direct_delay_samples] = 1.0
    tail_start = direct_delay_samples + round(0.002 * fs_hz)
    t_s = np.arange(n - tail_start) / fs_hz
    envelope = 10.0 ** (-3.0 * t_s / rt60_s)
    ir[tail_start:] += (
        10.0 ** (tail_level_db / 20.0) * envelope * rng.standard_normal(n - tail_start)
    )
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


def bandlimited_pulse(
    n_samples: int, delay_samples: float, fs_hz: float, band_hz: tuple[float, float]
) -> NDArray[np.float64]:
    """Zero-phase band-limited pulse delayed by an exact fractional number of samples.

    Built in the frequency domain as ``W(f)·exp(-j·2·pi·f·tau)``, with ``W`` real and smooth (Hann
    tapers over one octave inside each band edge), so the continuous pulse is symmetric about
    ``tau`` and its peak is exactly at ``delay_samples``. Circular over ``n_samples``.
    """
    freqs = np.fft.rfftfreq(n_samples, d=1.0 / fs_hz)
    f_low, f_high = band_hz
    window = np.zeros_like(freqs)
    rising = (freqs >= f_low) & (freqs < 2.0 * f_low)
    window[rising] = np.sin(0.5 * np.pi * np.log2(freqs[rising] / f_low)) ** 2
    window[(freqs >= 2.0 * f_low) & (freqs <= f_high / 2.0)] = 1.0
    falling = (freqs > f_high / 2.0) & (freqs <= f_high)
    window[falling] = np.cos(0.5 * np.pi * np.log2(freqs[falling] / (f_high / 2.0))) ** 2
    spectrum = window * np.exp(-2j * np.pi * freqs * delay_samples / fs_hz)
    if n_samples % 2 == 0:
        spectrum[-1] = spectrum[-1].real
    pulse: NDArray[np.float64] = np.fft.irfft(spectrum, n_samples)
    return pulse / float(np.max(np.abs(pulse)))


def exponential_noise_ir(
    *,
    t60_s: float,
    fs_hz: float,
    length_s: float,
    seed: int,
    noise_floor_db: float | None = None,
) -> NDArray[np.float64]:
    """Gaussian noise with an exponential envelope from sample 0, plus an optional noise floor.

    The decaying part has an RMS of 1 (0 dB) at ``t = 0`` and loses 60 dB of energy per
    ``t60_s`` (amplitude envelope ``10^(-3·t/t60)``), so its expected Schroeder curve has a slope
    of exactly ``-60 / t60_s`` dB/s. The optional floor is stationary Gaussian noise with RMS
    ``10^(noise_floor_db/20)``, drawn from an independent stream of the same seed.
    """
    rng = np.random.default_rng(seed)
    n = round(length_s * fs_hz)
    t_s = np.arange(n) / fs_hz
    ir: NDArray[np.float64] = 10.0 ** (-3.0 * t_s / t60_s) * rng.standard_normal(n)
    if noise_floor_db is not None:
        ir = ir + 10.0 ** (noise_floor_db / 20.0) * rng.standard_normal(n)
    return ir


def expected_band_energy(
    *,
    t60_s: float,
    n_samples: int,
    fs_hz: float,
    band_impulse_response: NDArray[np.float64],
    time_reversed: bool,
) -> NDArray[np.float64]:
    """Expected squared output of a band filter fed with exponentially decaying white noise.

    For white noise ``w`` with an envelope ``a(t)``, ``E[y(t)²] = sum_k h(k)² · a(t - k)²`` when
    filtering forward, and ``sum_k h(k)² · a(t + k)²`` when filtering time-reversed. This is the
    exact ensemble mean, so a decay analysis on ``sqrt(E[y²])`` shows the bias the filter adds,
    without the random scatter of a single noise realisation.

    Limits: it models the filter, not the pipeline (``analyse_ir`` and its broadband onset are
    tested separately); a smooth flat floor cannot expose noise-floor detection problems in
    narrow bands; and for oversampled bands ``h`` from an impulse at sample 0 drops the
    resampler's small non-causal precursor.
    """
    envelope_sq = 10.0 ** (-6.0 * np.arange(n_samples) / fs_hz / t60_s)
    kernel = band_impulse_response**2
    if time_reversed:
        energy = fftconvolve(envelope_sq[::-1], kernel)[:n_samples][::-1]
    else:
        energy = fftconvolve(envelope_sq, kernel)[:n_samples]
    clipped: NDArray[np.float64] = np.maximum(energy, 0.0)  # FFT rounding can dip below zero
    return clipped
