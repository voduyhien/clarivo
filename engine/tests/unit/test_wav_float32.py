"""Float32 WAV files of measured IRs (ADR-0008: ``ir/*.wav``, readable by REW and Smaart)."""

import struct
import wave
from pathlib import Path

import numpy as np
import pytest

from clarivo.adapters.sqlite_repo.wav import read_float32_wav, write_float32_wav
from clarivo.ports.errors import ProjectStorageError

FS_HZ = 48_000


def _ir(n: int, channels: int) -> np.ndarray:
    rng = np.random.default_rng(3)
    return rng.standard_normal((n, channels)) * 0.1


@pytest.mark.parametrize("channels", [1, 2, 3, 64])
def test_samples_come_back_to_float32_precision(tmp_path: Path, channels: int) -> None:
    samples = _ir(500, channels)
    path = tmp_path / "ir.wav"
    write_float32_wav(path, samples, FS_HZ)
    got, fs_hz = read_float32_wav(path)
    assert fs_hz == FS_HZ
    assert got.dtype == np.float64
    assert got.shape == samples.shape
    # Exactly the float32 rounding of the input: the file holds float32 (ADR-0008).
    np.testing.assert_array_equal(got, samples.astype(np.float32).astype(np.float64))


def test_the_header_is_ieee_float_with_a_fact_chunk(tmp_path: Path) -> None:
    path = tmp_path / "ir.wav"
    write_float32_wav(path, _ir(10, 2), FS_HZ)
    data = path.read_bytes()
    assert data[:4] == b"RIFF" and data[8:12] == b"WAVE"
    assert struct.unpack_from("<I", data, 4)[0] == len(data) - 8
    fmt = data.index(b"fmt ")
    tag, channels, rate, byte_rate, align, bits = struct.unpack_from("<HHIIHH", data, fmt + 8)
    assert (tag, channels, rate, byte_rate, align, bits) == (3, 2, FS_HZ, FS_HZ * 8, 8, 32)
    assert b"fact" in data


def test_more_than_two_channels_use_the_extensible_header(tmp_path: Path) -> None:
    path = tmp_path / "ir.wav"
    write_float32_wav(path, _ir(10, 3), FS_HZ)
    data = path.read_bytes()
    fmt = data.index(b"fmt ")
    assert struct.unpack_from("<H", data, fmt + 8)[0] == 0xFFFE


def test_no_temporary_file_is_left(tmp_path: Path) -> None:
    write_float32_wav(tmp_path / "ir.wav", _ir(10, 1), FS_HZ)
    assert [p.name for p in tmp_path.iterdir()] == ["ir.wav"]


def test_an_existing_file_is_replaced_whole(tmp_path: Path) -> None:
    path = tmp_path / "ir.wav"
    write_float32_wav(path, _ir(1000, 4), FS_HZ)
    small = _ir(5, 1)
    write_float32_wav(path, small, FS_HZ)
    np.testing.assert_array_equal(read_float32_wav(path)[0].shape, small.shape)


@pytest.mark.parametrize(
    ("samples", "fs_hz", "match"),
    [
        (np.zeros(10), FS_HZ, "n_samples, n_channels"),
        (np.zeros((10, 0)), FS_HZ, "channel"),
        (np.full((10, 1), np.nan), FS_HZ, "finite"),
        (np.full((10, 1), 1e39), FS_HZ, "float32"),
        (np.zeros((10, 1)), 0, "sample rate"),
    ],
)
def test_bad_input_is_refused(tmp_path: Path, samples: np.ndarray, fs_hz: int, match: str) -> None:
    with pytest.raises(ProjectStorageError, match=match):
        write_float32_wav(tmp_path / "ir.wav", samples, fs_hz)
    assert list(tmp_path.iterdir()) == []


def test_a_pcm_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "pcm.wav"
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(FS_HZ)
        out.writeframes(b"\x00\x00" * 10)
    with pytest.raises(ProjectStorageError, match="float32"):
        read_float32_wav(path)


@pytest.mark.parametrize(
    "corrupt",
    [
        lambda d: d[:20],
        lambda d: b"RIFX" + d[4:],
        lambda d: d[:-3],
        lambda d: d.replace(b"data", b"dat!"),
    ],
)
def test_a_damaged_file_is_refused(tmp_path: Path, corrupt: object) -> None:
    path = tmp_path / "ir.wav"
    write_float32_wav(path, _ir(10, 2), FS_HZ)
    assert callable(corrupt)
    path.write_bytes(corrupt(path.read_bytes()))
    with pytest.raises(ProjectStorageError):
        read_float32_wav(path)
