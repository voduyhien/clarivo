"""Property tests for the ring-out predictions (task 1.5) on random delayed loops."""

import math
from uuid import UUID

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.model.ringout import nyquist_ring_threshold, predict_ring_threshold
from clarivo.model.transfer_matrix import TransferMatrix

# 1 Hz bins up to 1 kHz; delays up to 20 ms turn the phase by at most 0.13 rad per bin, well
# inside the crossing search's limit (pi/4).
FREQS = np.arange(50.0, 1_000.0, 1.0)
BAND_HZ = (50.0, 1_000.0)
seeds = st.integers(min_value=0, max_value=2**32 - 1)
sizes = st.integers(min_value=1, max_value=4)


def _loop(
    k: int, n: int, seed: int
) -> tuple[TransferMatrix[ZoneId, LobeId], TransferMatrix[LobeId, ZoneId]]:
    """Random constant G and H paths, each with its own delay of 2-20 ms."""
    rng = np.random.default_rng(seed)
    zones = tuple(ZoneId(UUID(int=1_000 + i)) for i in range(k))
    lobes = tuple(LobeId(UUID(int=i)) for i in range(n))
    g = 0.3 * (rng.standard_normal((k, n)) + 1j * rng.standard_normal((k, n)))
    gain = rng.uniform(0.1, 1.0, (n, k))
    delay_s = rng.uniform(0.002, 0.020, (n, k))
    h = (gain[None] * np.exp(-2j * np.pi * FREQS[:, None, None] * delay_s[None])).astype(
        np.complex128
    )
    return (
        TransferMatrix(
            freqs_hz=FREQS,
            values=np.broadcast_to(g, (FREQS.size, k, n)).astype(np.complex128),
            row_ids=zones,
            column_ids=lobes,
        ),
        TransferMatrix(freqs_hz=FREQS, values=h, row_ids=lobes, column_ids=zones),
    )


@settings(deadline=None, max_examples=40)
@given(k=sizes, n=sizes, seed=seeds)
def test_the_phase_aware_threshold_is_never_below_rho(k: int, n: int, seed: int) -> None:
    g, h = _loop(k, n, seed)
    rho = predict_ring_threshold(g, h, band_hz=BAND_HZ)
    nyquist = nyquist_ring_threshold(g, h, band_hz=BAND_HZ)
    # A crossing value is |λ| at a bin or on a chord between bins, never above rho at either
    # bin; 1e-9 dB covers floating-point rounding of the eigenvalues.
    assert nyquist.master_db >= rho.master_db - 1e-9 or math.isinf(rho.master_db)
