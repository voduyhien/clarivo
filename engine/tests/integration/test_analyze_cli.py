"""Integration tests for the ``clarivo-analyze`` command (WAV impulse response -> ISO 3382)."""

import json
from pathlib import Path

import numpy as np
import pytest
from scipy.io import wavfile

from clarivo.cli.analyze import main, wav_to_float
from clarivo.dsp.sti import male_speech_band_levels_dbspl, sti_indirect
from dsp_signals import exponential_noise_ir

FS_HZ = 48_000
T60_S = 0.6
# One realisation of decaying noise scatters T30 by 2.3 % (1 standard deviation, 40 seeds) in the
# 1 kHz octave at T = 0.6 s, and by 4.1 % in the 1 kHz third octave; 6 % is 2.6 octave standard
# deviations. Accuracy itself is tested on exact band energies in tests/unit/test_room_acoustics.
SINGLE_IR_TOLERANCE = 0.06


def _ir(fs_hz: int = FS_HZ) -> np.ndarray:
    tail = exponential_noise_ir(
        t60_s=T60_S, fs_hz=float(fs_hz), length_s=1.5, noise_floor_db=-75.0, seed=21
    )
    ir = np.concatenate([np.zeros(100), tail])
    return 0.5 * ir / float(np.max(np.abs(ir)))


def _write(path: Path, data: np.ndarray, fs_hz: int = FS_HZ) -> Path:
    wavfile.write(path, fs_hz, data)
    return path


def test_prints_a_table_per_octave_band(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    wav = _write(tmp_path / "room.wav", _ir().astype(np.float32))

    assert main([str(wav)]) == 0

    out = capsys.readouterr().out
    assert "room.wav" in out and "48000 Hz" in out
    for heading in ("EDT", "T20", "T30", "C50", "C80", "D50", "INR"):
        assert heading in out
    assert any(line.lstrip().startswith("1000") for line in out.splitlines())


def test_json_output_has_every_band_and_value(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    wav = _write(tmp_path / "room.wav", _ir().astype(np.float32))

    assert main([str(wav), "--bands", "third", "--json"]) == 0

    report = json.loads(capsys.readouterr().out)
    assert report["fs_hz"] == FS_HZ
    assert report["onset_s"] == pytest.approx(100 / FS_HZ, abs=1 / FS_HZ)
    centres = [band["center_hz"] for band in report["bands"]]
    assert centres[0] == pytest.approx(50.1, abs=0.1) and centres[-1] == pytest.approx(10_000.0)
    one_khz = next(b for b in report["bands"] if b["center_hz"] == pytest.approx(1_000.0))
    assert set(one_khz) >= {"edt_s", "t20_s", "t30_s", "c50_db", "c80_db", "d50", "inr_db"}


def test_octave_t30_reads_the_decay(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    wav = _write(tmp_path / "room.wav", _ir().astype(np.float32))

    assert main([str(wav), "--json"]) == 0

    report = json.loads(capsys.readouterr().out)
    one_khz = next(b for b in report["bands"] if b["center_hz"] == pytest.approx(1_000.0))
    assert one_khz["t30_s"]["value"] == pytest.approx(T60_S, rel=SINGLE_IR_TOLERANCE)


def test_integer_wav_gives_the_same_result_as_float(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ir = _ir()
    float_wav = _write(tmp_path / "f.wav", ir.astype(np.float32))
    int_wav = _write(tmp_path / "i.wav", np.round(ir * 2**31).astype(np.int32))

    assert main([str(float_wav), "--json"]) == 0
    from_float = json.loads(capsys.readouterr().out)
    assert main([str(int_wav), "--json"]) == 0
    from_int = json.loads(capsys.readouterr().out)

    for a, b in zip(from_float["bands"], from_int["bands"], strict=True):
        # float32 keeps 24 bits, int32 31: both far below the -75 dB floor of the signal.
        assert b["t30_s"]["value"] == pytest.approx(a["t30_s"]["value"], rel=1e-4)


def test_selects_a_channel(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ir = _ir().astype(np.float32)
    stereo = np.stack([np.zeros_like(ir), ir], axis=1)
    stereo[0, 0] = 1e-3  # channel 0 is (almost) silent
    wav = _write(tmp_path / "stereo.wav", stereo)

    assert main([str(wav), "--channel", "1", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["channel"] == 1
    assert report["onset_s"] == pytest.approx(100 / FS_HZ, abs=1 / FS_HZ)


def test_channel_out_of_range_is_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    wav = _write(tmp_path / "mono.wav", _ir().astype(np.float32))

    assert main([str(wav), "--channel", "2"]) == 2
    assert "channel 2" in capsys.readouterr().err


def test_bands_above_nyquist_are_left_out_with_a_note(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    wav = _write(tmp_path / "low.wav", _ir(16_000).astype(np.float32), fs_hz=16_000)

    assert main([str(wav), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert max(b["center_hz"] for b in report["bands"]) < 8_000.0 / 1.5
    assert any("8000" in note or "7943" in note for note in report["notes"])


def test_bands_the_filter_bank_refuses_are_left_out_with_a_note(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # At 22.05 kHz the 8 kHz third-octave (upper edge 8.91 kHz) lies below Nyquist but above
    # 0.4·fs = 8.82 kHz, where the filter bank refuses it; the tool must skip it, not fail.
    wav = _write(tmp_path / "cd.wav", _ir(22_050).astype(np.float32), fs_hz=22_050)

    assert main([str(wav), "--bands", "third", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert max(b["center_hz"] for b in report["bands"]) < 7_000.0
    assert any("7943" in note for note in report["notes"])


def test_a_sample_rate_too_low_for_every_band_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # At 100 Hz, 0.4·fs = 40 Hz lies below the upper edge of the lowest (63 Hz) octave.
    wav = _write(tmp_path / "slow.wav", np.zeros(1_000, dtype=np.float32), fs_hz=100)

    assert main([str(wav)]) == 1
    assert "no band fits" in capsys.readouterr().err


def test_invalid_values_are_shown_with_their_reason(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    noisy = exponential_noise_ir(
        t60_s=0.6, fs_hz=float(FS_HZ), length_s=1.5, noise_floor_db=-40.0, seed=22
    )
    wav = _write(tmp_path / "noisy.wav", (0.5 * noisy / np.max(np.abs(noisy))).astype(np.float32))

    assert main([str(wav)]) == 0
    out = capsys.readouterr().out
    assert "—" in out
    assert "45 dB" in out  # the T30 reason names the INR it needed


def test_missing_file_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(tmp_path / "missing.wav")]) == 1
    assert "missing.wav" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (np.array([0, 255, 128], dtype=np.uint8), [-1.0, 127.0 / 128.0, 0.0]),
        (np.array([-32768, 16384], dtype=np.int16), [-1.0, 0.5]),
        # scipy returns 24-bit WAV left-justified in int32: full scale is still 2**31.
        (np.array([-(2**31), 2**30], dtype=np.int32), [-1.0, 0.5]),
        (np.array([0.25], dtype=np.float32), [0.25]),
    ],
    ids=["uint8", "int16", "int32-or-24bit", "float32"],
)
def test_wav_samples_are_scaled_to_full_scale_one(data: np.ndarray, expected: list[float]) -> None:
    assert wav_to_float(data) == pytest.approx(expected, abs=1e-12)


def test_sti_is_the_indirect_sti_of_the_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ir = _ir()
    wav = _write(tmp_path / "room.wav", ir.astype(np.float32))

    assert main([str(wav), "--sti", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    expected = sti_indirect(
        wav_to_float(ir.astype(np.float32)),
        fs_hz=float(FS_HZ),
        speech_band_dbspl=male_speech_band_levels_dbspl(60.0),
    )
    assert report["sti"]["value"] == pytest.approx(expected.sti, abs=1e-12)
    assert report["sti"]["mti"] == pytest.approx(list(expected.mti), abs=1e-12)
    assert report["sti"]["speech_dba"] == 60.0
    assert report["sti"]["noise_dbspl"] is None


def test_sti_appears_in_the_table(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    wav = _write(tmp_path / "room.wav", _ir().astype(np.float32))

    assert main([str(wav), "--sti"]) == 0
    assert "STI 0." in capsys.readouterr().out


def test_sti_uses_the_given_speech_level_and_noise(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ir = _ir()
    wav = _write(tmp_path / "room.wav", ir.astype(np.float32))
    noise = "50,45,40,35,30,25,20"

    assert main([str(wav), "--sti", "--speech-dba", "66", "--noise-dbspl", noise, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    expected = sti_indirect(
        wav_to_float(ir.astype(np.float32)),
        fs_hz=float(FS_HZ),
        speech_band_dbspl=male_speech_band_levels_dbspl(66.0),
        noise_band_dbspl=np.array([50.0, 45.0, 40.0, 35.0, 30.0, 25.0, 20.0]),
    )
    assert report["sti"]["value"] == pytest.approx(expected.sti, abs=1e-12)
    assert report["sti"]["noise_dbspl"] == [50.0, 45.0, 40.0, 35.0, 30.0, 25.0, 20.0]


@pytest.mark.parametrize(
    "args",
    [
        ["--sti", "--noise-dbspl", "1,2,3"],
        ["--sti", "--noise-dbspl", "a,b,c,d,e,f,g"],
        ["--sti", "--noise-dbspl", "nan,1,1,1,1,1,1"],
        ["--sti", "--speech-dba", "nan"],
        ["--sti", "--speech-dba", "inf"],
        ["--speech-dba", "60"],
    ],
    ids=["three-values", "not-numbers", "noise-nan", "speech-nan", "speech-inf", "speech-alone"],
)
def test_sti_options_are_checked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], args: list[str]
) -> None:
    wav = _write(tmp_path / "room.wav", _ir().astype(np.float32))
    with pytest.raises(SystemExit) as stop:
        main([str(wav), *args])
    assert stop.value.code == 2
    assert capsys.readouterr().err


def test_sti_that_cannot_be_computed_gives_a_reason(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # At 22.05 kHz the 8 kHz octave lies above the filter bank limit, so STI has no value.
    wav = _write(tmp_path / "cd.wav", _ir(22_050).astype(np.float32), fs_hz=22_050)

    assert main([str(wav), "--sti", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["sti"]["value"] is None
    assert "7943 Hz" in report["sti"]["reason"]

    assert main([str(wav), "--sti"]) == 0
    out = capsys.readouterr().out
    assert "STI —" in out
    assert "STI: the 7943 Hz band" in out
