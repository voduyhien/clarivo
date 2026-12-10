"""Reproduce the B·T gate statistics of decision A8 (task 2.1).

Run from ``engine/``::

    uv run python tests/data/reference/task_2_1/bt_gate_stats.py

For the 100 Hz one-third-octave band and true decay times 0.3, 0.5, 0.7 and 1.0 s, 40 synthetic
impulse responses each (seeds 0..39, noise floor -80 dB) are analysed without the gate. Only
realisations where Lundeby found a decay and EDT, T20 and T30 are all valid are counted (hence
denominators below 40). For each, the script prints how many EDT and T20 values pass
``B·T >= 16`` when T is the parameter's own value and when T is T30, and the mean of the values
that pass, relative to the true decay time. Deterministic: fixed seeds, no I/O.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))  # engine/tests, for dsp_signals

from clarivo.dsp.bands import third_octave_bands
from clarivo.dsp.decay import find_onset
from clarivo.dsp.filterbank import apply_band_filter, design_band_filter
from clarivo.dsp.room_acoustics import MIN_BANDWIDTH_TIME_PRODUCT, decay_parameters
from dsp_signals import exponential_noise_ir

FS_HZ = 48_000.0
TRUE_T60_S = (0.3, 0.5, 0.7, 1.0)
SEEDS = range(40)
NOISE_FLOOR_DB = -80.0
LEADING_ZEROS = 200


def main() -> None:
    """Print the pass counts and means for both choices of T."""
    (band,) = third_octave_bands(100.0, 100.0)
    bandwidth_hz = band.upper_hz - band.lower_hz
    filt = design_band_filter(band, fs_hz=FS_HZ)
    for t60_s in TRUE_T60_S:
        rows = []
        for seed in SEEDS:
            tail = exponential_noise_ir(
                t60_s=t60_s,
                fs_hz=FS_HZ,
                length_s=max(1.0, 3.0 * t60_s),
                noise_floor_db=NOISE_FLOOR_DB,
                seed=seed,
            )
            ir = np.concatenate([np.zeros(LEADING_ZEROS), tail])
            params = decay_parameters(
                apply_band_filter(ir, filt, time_reversed=True)[find_onset(ir) :], fs_hz=FS_HZ
            )
            values = (params.edt_s.value, params.t20_s.value, params.t30_s.value)
            if all(v is not None for v in values):
                rows.append(values)
        table = np.array(rows, dtype=np.float64)
        for label, gate_column in (("own", None), ("T30", 2)):
            parts = []
            for name, column in (("EDT", 0), ("T20", 1)):
                gate = table[:, column if gate_column is None else gate_column]
                passing = bandwidth_hz * gate >= MIN_BANDWIDTH_TIME_PRODUCT
                mean = np.mean(table[passing, column]) / t60_s if passing.any() else float("nan")
                parts.append(f"{name} {int(passing.sum())}/{len(table)} pass, mean {mean:.2f} T")
            line = f"T={t60_s} s B·T={bandwidth_hz * t60_s:.1f} gate={label}: " + "; ".join(parts)
            sys.stdout.write(line + "\n")


if __name__ == "__main__":
    main()
