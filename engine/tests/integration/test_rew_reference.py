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
from clarivo.dsp.sti import male_speech_band_levels_dbspl, sti_indirect
from dsp_signals import exponential_noise_ir

REFERENCE_DIR: Final = Path(__file__).resolve().parents[1] / "data" / "reference" / "rew"
# Phase file, task 2.1: T30 and EDT within 5 %, C50 within 0.5 dB of REW.
TIME_TOLERANCE: Final = 0.05
C50_TOLERANCE_DB: Final = 0.5
# Phase file, task 2.2: STI within 0.02 of REW.
STI_TOLERANCE: Final = 0.02
# REW's STI from an IR is compared for male speech at the reference level without noise
# (README); at 60 dBA masking and threshold change the STI by under 0.005 (test_sti).
REFERENCE_SPEECH_DBA: Final = 60.0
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


def rew_differences(wav: Path) -> list[str]:
    """Every value of ``wav``'s REW sidecar that Clarivo misses by more than the tolerance."""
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
    rew_sti = reference.get("sti")
    if rew_sti is not None:
        ours_sti = sti_indirect(
            ir,
            fs_hz=fs_hz,
            speech_band_dbspl=male_speech_band_levels_dbspl(REFERENCE_SPEECH_DBA),
        ).sti
        if abs(ours_sti - rew_sti) > STI_TOLERANCE:
            failures.append(f"sti: Clarivo {ours_sti:.3f}, REW {rew_sti:.3f}")
    return failures


@pytest.mark.skipif(
    not CASES,
    reason="no REW reference IRs yet: Hiển provides >= 5 (task 2.1 question A1, Phase 2 gate)",
)
@pytest.mark.parametrize("wav", CASES, ids=lambda p: p.stem)
def test_matches_rew(wav: Path) -> None:
    failures = rew_differences(wav)
    assert not failures, "\n".join(failures)


class TestComparisonItself:
    """The comparison runs on synthetic files, so it is known to work before REW data exists."""

    FS_HZ = 48_000

    def _case(self, tmp_path: Path, **overrides: object) -> Path:
        ir = exponential_noise_ir(
            t60_s=0.6, fs_hz=float(self.FS_HZ), length_s=1.5, noise_floor_db=-80.0, seed=5
        )
        wav = tmp_path / "synthetic.wav"
        wavfile.write(wav, self.FS_HZ, (0.5 * ir / float(np.max(np.abs(ir)))).astype(np.float32))
        fs_hz, samples = _read(wav)
        bands, _ = supported_bands("octave", fs_hz)
        result = analyse_ir(samples, fs_hz=fs_hz, bands=bands)
        nominal = [125, 250, 500, 1000, 2000, 4000]
        entries = [_entry(result.bands, float(f)) for f in nominal]
        sidecar: dict[str, object] = {
            "wav_sha256": hashlib.sha256(wav.read_bytes()).hexdigest(),
            "rew_version": "synthetic",
            "rew_settings": "values copied from Clarivo itself",
            "bands_hz": nominal,
            "edt_s": [e.edt_s.value for e in entries],
            "t30_s": [e.t30_s.value for e in entries],
            "c50_db": [e.c50_db.value for e in entries],
            "sti": sti_indirect(
                samples,
                fs_hz=fs_hz,
                speech_band_dbspl=male_speech_band_levels_dbspl(REFERENCE_SPEECH_DBA),
            ).sti,
        }
        sidecar.update(overrides)
        wav.with_suffix(".json").write_text(json.dumps(sidecar), encoding="utf-8")
        return wav

    def test_identical_values_pass(self, tmp_path: Path) -> None:
        assert rew_differences(self._case(tmp_path)) == []

    def test_an_sti_beyond_the_tolerance_is_reported(self, tmp_path: Path) -> None:
        wav = self._case(tmp_path)
        sidecar = json.loads(wav.with_suffix(".json").read_text(encoding="utf-8"))
        sidecar["sti"] += 1.5 * STI_TOLERANCE
        wav.with_suffix(".json").write_text(json.dumps(sidecar), encoding="utf-8")
        assert [f for f in rew_differences(wav) if f.startswith("sti")]

    def test_a_t30_beyond_the_tolerance_is_reported(self, tmp_path: Path) -> None:
        wav = self._case(tmp_path)
        sidecar = json.loads(wav.with_suffix(".json").read_text(encoding="utf-8"))
        sidecar["t30_s"][3] *= 1.0 + 1.5 * TIME_TOLERANCE
        wav.with_suffix(".json").write_text(json.dumps(sidecar), encoding="utf-8")
        failures = rew_differences(wav)
        assert failures
        assert all(f.startswith("t30_s @ 1000 Hz") for f in failures)

    def test_a_missing_sti_is_not_compared(self, tmp_path: Path) -> None:
        assert rew_differences(self._case(tmp_path, sti=None)) == []

    def test_a_changed_file_is_refused(self, tmp_path: Path) -> None:
        wav = self._case(tmp_path, wav_sha256="0" * 64)
        with pytest.raises(AssertionError):
            rew_differences(wav)
