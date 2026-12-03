"""Property test: sub-sample delay to within 0.1 sample at common sample rates (task 1.1)."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from clarivo.dsp.delay import estimate_delay_samples
from dsp_signals import bandlimited_pulse

N = 4_096
REQUIRED_ACCURACY_SAMPLES = 0.1


@settings(deadline=None, max_examples=60)
@given(
    delay=st.floats(min_value=0.0, max_value=2_000.0, exclude_max=True),
    fs_hz=st.sampled_from([44_100.0, 48_000.0, 96_000.0]),
)
def test_any_fractional_delay_is_found(delay: float, fs_hz: float) -> None:
    ir = bandlimited_pulse(N, delay, fs_hz, (20.0, 20_000.0))
    assert estimate_delay_samples(ir) == pytest.approx(delay, abs=REQUIRED_ACCURACY_SAMPLES)
