"""A simulated single-channel feedback loop with a known threshold, for detector tests.

mic[n] = noise[n] + g · R(mic)[n - D]: a 1 kHz resonator R (peak gain exactly 1, scipy iirpeak)
behind a 34 ms delay D (the Scarlett round trip measured on 2026-12-07). The loop gain peaks
at ``g`` at 1 kHz; its phase turns by 2π every 1/D = 29 Hz, so a phase crossing lies within
15 Hz of the peak, where |R| > 0.99 (Q = 5, half-power bandwidth 200 Hz). The threshold is
therefore g = 0 dB to within 0.1 dB. An optional soft limiter holds the loop signal at a fixed
level, as a Tesira zone limiter would.
"""

from collections.abc import Iterator

import numpy as np
import scipy.signal
from numpy.typing import NDArray

FS_HZ = 48_000.0
LOOP_DELAY_SAMPLES = 1_632  # 34 ms at 48 kHz
RESONANCE_HZ = 1_000.0
NOISE_RMS = 1e-3  # -60 dBFS room noise at the mic


def simulate_loop(
    gain_db_steps: list[tuple[float, float]],
    *,
    limiter_amplitude: float | None = None,
    block: int = 512,
    seed: int = 0,
) -> Iterator[NDArray[np.float64]]:
    """Yield successive mic blocks, shape ``(block, 1)``, of the loop.

    Args:
        gain_db_steps: ``(duration_s, loop gain in dB at the peak)`` segments, played in order.
        limiter_amplitude: Soft-limit the loop signal at this amplitude (tanh), or None.
        block: Samples per block; must not exceed the loop delay.
        seed: Noise seed.
    """
    assert block <= LOOP_DELAY_SAMPLES
    b, a = scipy.signal.iirpeak(RESONANCE_HZ, Q=5.0, fs=FS_HZ)
    gains = np.concatenate([np.full(round(d * FS_HZ), 10 ** (g / 20)) for d, g in gain_db_steps])
    n = gains.size
    rng = np.random.default_rng(seed)
    noise = NOISE_RMS * rng.standard_normal(n)
    mic = np.zeros(n)
    zi = np.zeros(max(len(a), len(b)) - 1)
    for start in range(0, n, block):
        stop = min(start + block, n)
        src = np.zeros(stop - start)
        lo = start - LOOP_DELAY_SAMPLES
        if lo + src.size > 0:
            first = max(lo, 0)
            src[first - lo :] = mic[first : lo + src.size]
        looped, zi = scipy.signal.lfilter(b, a, src, zi=zi)
        looped = gains[start:stop] * looped
        if limiter_amplitude is not None:
            looped = limiter_amplitude * np.tanh(looped / limiter_amplitude)
        mic[start:stop] = noise[start:stop] + looped
        yield mic[start:stop].reshape(-1, 1)
