"""Clarivo against REW on real impulse responses (task 2.1; Phase 2 gate needs >= 5 files).

Each ``tests/data/reference/rew/<name>.wav`` with a ``<name>.json`` beside it (format in the
README there) is analysed in octave bands and compared with the REW values for the same file.
Tolerances come from the phase file and are not to be widened: a mismatch is analysed instead.
"""

import hashlib
import json
from pathlib import Path
from typing import Final

import numpy as np
import pytest
from scipy.io import wavfile

from clarivo.cli.analyze import supported_bands, wav_to_float
from clarivo.dsp.room_acoustics import BandParameters, analyse_ir

REFERENCE_DIR: Final = Path(__file__).resolve().parents[1] / "data" / "reference" / "rew"
# Phase file, task 2.1: T30 and EDT within 5 %, C50 within 0.5 dB of REW.
TIME_TOLERANCE: Final = 0.05
C50_TOLERANCE_DB: Final = 0.5
# Nominal band labels (125, 250 …) differ from the exact base-10 centres by under 2 %; octave
# neighbours are a factor of 2 apart, so 6 % can never match the wrong band.
NOMINAL_MATCH: Final = 0.06

CASES: Final = sorted(p for p in REFERENCE_DIR.glob("*.wav") if p.with_suffix(".json").exists())


def _read(path: Path) -> tuple[float, np.ndarray]:
    fs_hz, data = wavfile.read(path)
    samples = wav_to_float(data)
    return float(fs_hz), samples if samples.ndim == 1 else samples[:, 0]


def _entry(entries: tuple[BandParameters, ...], nominal_hz: float) -> BandParameters:
    for entry in entries:
        if abs(entry.band.center_hz / nominal_hz - 1.0) < NOMINAL_MATCH:
            return entry
    msg = f"no octave band near {nominal_hz} Hz"
    raise AssertionError(msg)


@pytest.mark.skipif(
    not CASES,
    reason="no REW reference IRs yet: Hiển provides >= 5 (task 2.1 question A1, Phase 2 gate)",
)
@pytest.mark.parametrize("wav", CASES, ids=lambda p: p.stem)
def test_matches_rew(wav: Path) -> None:
    reference = json.loads(wav.with_suffix(".json").read_text(encoding="utf-8"))
    assert hashlib.sha256(wav.read_bytes()).hexdigest() == reference["wav_sha256"]
    for key in ("edt_s", "t30_s", "c50_db"):
        assert len(reference[key]) == len(reference["bands_hz"]), (
            f"{wav.with_suffix('.json').name}: {key} has {len(reference[key])} values for "
            f"{len(reference['bands_hz'])} bands"
        )
    fs_hz, ir = _read(wav)
    # The same bands clarivo-analyze uses, so the comparison matches what Hiển sees.
    bands, _ = supported_bands("octave", fs_hz)
    result = analyse_ir(ir, fs_hz=fs_hz, bands=bands)

    failures = []
    for i, nominal_hz in enumerate(reference["bands_hz"]):
        entry = _entry(result.bands, float(nominal_hz))
        for key, ours in (("edt_s", entry.edt_s), ("t30_s", entry.t30_s)):
            rew = reference[key][i]
            if rew is not None and (
                ours.value is None or abs(ours.value / rew - 1.0) > TIME_TOLERANCE
            ):
                failures.append(f"{key} @ {nominal_hz} Hz: Clarivo {ours}, REW {rew}")
        rew_c50 = reference["c50_db"][i]
        if rew_c50 is not None and (
            entry.c50_db.value is None or abs(entry.c50_db.value - rew_c50) > C50_TOLERANCE_DB
        ):
            failures.append(f"c50_db @ {nominal_hz} Hz: Clarivo {entry.c50_db}, REW {rew_c50}")
    assert not failures, "\n".join(failures)
