"""Property tests: stationary room noise never trips the feedback detector, whatever the block
size, noise level (below the ceiling) or seed."""

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from clarivo.application import SafetyGuard
from clarivo.application.feedback_detector import FeedbackDetector

FS_HZ = 48_000.0


@settings(max_examples=15, deadline=None)
@given(
    block=st.integers(min_value=1, max_value=4_096),
    noise_dbfs=st.floats(min_value=-90.0, max_value=-40.0),
    seed=st.integers(min_value=0, max_value=2**32 - 1),
)
def test_stationary_noise_never_trips(block: int, noise_dbfs: float, seed: int) -> None:
    # 2.5 s: one full 1 s growth window plus margin. White noise peaks stay below the -20 dBFS
    # ceiling: at -40 dBFS RMS a 5.5-sigma sample is -25 dBFS.
    rng = np.random.default_rng(seed)
    signal = 10 ** (noise_dbfs / 20) * rng.standard_normal((round(2.5 * FS_HZ), 1))
    guard = SafetyGuard()
    detector = FeedbackDetector(guard, fs_hz=FS_HZ, n_channels=1)
    for start in range(0, signal.shape[0], block):
        detector.feed(signal[start : start + block])
    assert not guard.is_tripped()
