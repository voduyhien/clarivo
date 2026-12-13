"""Float32 WAV files of measured IRs (ADR-0008: ``ir/*.wav``).

Written by hand with ``struct`` (the standard ``wave`` module writes PCM only), in the layout REW
and Smaart read: IEEE float, 32 bit, a ``fact`` chunk, and the WAVE_FORMAT_EXTENSIBLE header for
more than two channels (Microsoft, "Multiple channel audio data and WAVE files", 2017).

A file is written next to its target and moved over it only when complete and flushed to disk,
so a crash leaves either the old file or the new one, never half of one.
"""

from __future__ import annotations

import os
import struct
import sys
import time
import uuid
from pathlib import Path
from typing import BinaryIO, Final

import numpy as np
from numpy.typing import NDArray

from clarivo.ports.errors import ProjectStorageError

_FORMAT_IEEE_FLOAT: Final = 0x0003
_FORMAT_EXTENSIBLE: Final = 0xFFFE
# KSDATAFORMAT_SUBTYPE_IEEE_FLOAT, the GUID that says "IEEE float" in an extensible header.
_SUBTYPE_IEEE_FLOAT: Final = bytes.fromhex("0300000000001000800000aa00389b71")
_BITS: Final = 32
_BYTES_PER_SAMPLE: Final = _BITS // 8
# Plain WAVE_FORMAT_IEEE_FLOAT is defined for mono and stereo only.
_MAX_PLAIN_CHANNELS: Final = 2
_NDIM: Final = 2  # (n_samples, n_channels)
_FLOAT32_MAX: Final = float(np.finfo(np.float32).max)
_FMT_PLAIN: Final = "<HHIIHHH"  # tag, channels, rate, byte rate, align, bits, cbSize = 0
_FMT_EXTENSIBLE: Final = "<HHIIHHHHI16s"  # ... cbSize = 22, valid bits, channel mask, GUID
_EXTENSIBLE_EXTRA_BYTES: Final = 22
_CHUNK_HEADER: Final = "<4sI"
_CHUNK_HEADER_BYTES: Final = 8
_RIFF_HEADER_BYTES: Final = 12
_FMT_COMMON: Final = "<HHIIHH"
# Windows: a scanner or indexer holds a new file for tens of milliseconds; five tries with a
# growing wait (50, 100, ... ms, 0.5 s in all) outlast that without stalling a save for long.
_REPLACE_ATTEMPTS: Final = 5
_REPLACE_RETRY_S: Final = 0.05
# Read once, as plain bools, so both branches stay type-checked on every OS.
_ON_MACOS: Final[bool] = sys.platform == "darwin"
_ON_WINDOWS: Final[bool] = sys.platform == "win32"
_MACOS_SYNC_PRAGMAS: Final = ("PRAGMA fullfsync = ON", "PRAGMA checkpoint_fullfsync = ON")


def write_float32_wav(path: Path, samples: NDArray[np.float64], fs_hz: int) -> None:
    """Write ``samples`` (n_samples, n_channels) as a float32 WAV, replacing ``path`` atomically.

    Raises:
        ProjectStorageError: If the samples are not finite, do not fit float32, have no channel,
            or the sample rate is not a positive integer; or if writing fails.
    """
    data = _as_float32(samples)
    if isinstance(fs_hz, bool) or not isinstance(fs_hz, int) or fs_hz <= 0:
        msg = f"the sample rate must be a positive whole number of Hz, got {fs_hz!r}"
        raise ProjectStorageError(msg)
    n_samples, channels = data.shape
    payload = data.astype("<f4").tobytes()
    if channels <= _MAX_PLAIN_CHANNELS:
        fmt = struct.pack(
            _FMT_PLAIN,
            _FORMAT_IEEE_FLOAT,
            channels,
            fs_hz,
            fs_hz * channels * _BYTES_PER_SAMPLE,
            channels * _BYTES_PER_SAMPLE,
            _BITS,
            0,
        )
    else:
        fmt = struct.pack(
            _FMT_EXTENSIBLE,
            _FORMAT_EXTENSIBLE,
            channels,
            fs_hz,
            fs_hz * channels * _BYTES_PER_SAMPLE,
            channels * _BYTES_PER_SAMPLE,
            _BITS,
            _EXTENSIBLE_EXTRA_BYTES,
            _BITS,
            0,  # no speaker positions: these are measurement channels
            _SUBTYPE_IEEE_FLOAT,
        )
    body = (
        b"WAVE"
        + _chunk(b"fmt ", fmt)
        + _chunk(b"fact", struct.pack("<I", n_samples))
        + _chunk(b"data", payload)
    )
    write_atomically(path, b"RIFF" + struct.pack("<I", len(body)) + body)


def read_float32_wav(path: Path) -> tuple[NDArray[np.float64], int]:
    """Read a float32 WAV written by :func:`write_float32_wav`.

    Returns:
        The samples (n_samples, n_channels) as float64, and the sample rate in Hz.

    Raises:
        ProjectStorageError: If the file is missing, damaged, or not 32-bit IEEE float.
    """
    try:
        raw = path.read_bytes()
    except OSError as error:
        msg = f"cannot read {path}: {error}"
        raise ProjectStorageError(msg) from error
    chunks = _chunks(raw, path)
    if b"fmt " not in chunks or b"data" not in chunks:
        msg = f"{path} has no fmt or data chunk"
        raise ProjectStorageError(msg)
    fmt = chunks[b"fmt "]
    if len(fmt) < struct.calcsize(_FMT_COMMON):
        msg = f"{path}: fmt chunk too short"
        raise ProjectStorageError(msg)
    tag, channels, fs_hz, _, align, bits = struct.unpack_from(_FMT_COMMON, fmt)
    is_float = tag == _FORMAT_IEEE_FLOAT or (
        tag == _FORMAT_EXTENSIBLE
        and len(fmt) >= struct.calcsize(_FMT_EXTENSIBLE)
        and struct.unpack_from(_FMT_EXTENSIBLE, fmt)[-1] == _SUBTYPE_IEEE_FLOAT
    )
    if not is_float or bits != _BITS or channels < 1 or align != channels * _BYTES_PER_SAMPLE:
        msg = f"{path} is not a 32-bit float32 WAV (format {tag:#x}, {bits} bit)"
        raise ProjectStorageError(msg)
    data = chunks[b"data"]
    if len(data) % align:
        msg = f"{path}: data chunk is not a whole number of frames"
        raise ProjectStorageError(msg)
    samples = np.frombuffer(data, dtype="<f4").reshape(-1, channels).astype(np.float64)
    return samples, int(fs_hz)


def write_atomically(path: Path, content: bytes) -> None:
    """Write ``content`` to ``path`` through a flushed temporary file and a rename.

    Raises:
        ProjectStorageError: If writing fails; the temporary file is removed.
    """
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as out:
            out.write(content)
            flush_to_disk(out)
        replace_path(temporary, path)
        sync_directory(path.parent)
    except OSError as error:
        temporary.unlink(missing_ok=True)
        msg = f"cannot write {path}: {error}"
        raise ProjectStorageError(msg) from error


def flush_to_disk(stream: BinaryIO) -> None:
    """Flush a file all the way to the disk.

    On macOS ``fsync`` leaves the data in the drive's cache; ``F_FULLFSYNC`` writes it out
    (Apple, fsync(2) and fcntl(2) man pages). Elsewhere ``fsync`` does.
    """
    stream.flush()
    _sync_fd(stream.fileno())


def full_sync_pragmas() -> tuple[str, ...]:
    """SQLite settings that make its syncs reach the disk on this OS (macOS needs F_FULLFSYNC)."""
    return _MACOS_SYNC_PRAGMAS if _ON_MACOS else ()


def replace_path(source: Path, target: Path) -> None:
    """Rename ``source`` over ``target``, retrying briefly on Windows.

    On Windows a file or folder another program has open (an antivirus scan, the search
    indexer, a sync client) cannot be replaced for a moment; macOS has no such case.

    Raises:
        OSError: If it still fails after the retries.
    """
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            source.replace(target)
        except PermissionError:
            if not _ON_WINDOWS or attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(_REPLACE_RETRY_S * (attempt + 1))
        else:
            return


def sync_directory(directory: Path) -> None:
    """Flush a directory entry (a rename) to disk; Windows has no such call and needs none."""
    if _ON_WINDOWS:
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        _sync_fd(fd)
    finally:
        os.close(fd)


if sys.platform == "darwin":
    import fcntl

    def _sync_fd(fd: int) -> None:
        fcntl.fcntl(fd, fcntl.F_FULLFSYNC)

else:

    def _sync_fd(fd: int) -> None:
        os.fsync(fd)


def _as_float32(samples: NDArray[np.float64]) -> NDArray[np.float32]:
    if samples.ndim != _NDIM:
        msg = f"samples must be (n_samples, n_channels), got shape {samples.shape}"
        raise ProjectStorageError(msg)
    if samples.shape[1] < 1:
        msg = "samples need at least one channel"
        raise ProjectStorageError(msg)
    if not np.all(np.isfinite(samples)):
        msg = "samples must be finite"
        raise ProjectStorageError(msg)
    if samples.size and float(np.max(np.abs(samples))) > _FLOAT32_MAX:
        msg = "samples exceed the float32 range"
        raise ProjectStorageError(msg)
    return samples.astype(np.float32)


def _chunk(name: bytes, payload: bytes) -> bytes:
    padding = b"\x00" if len(payload) % 2 else b""
    return struct.pack(_CHUNK_HEADER, name, len(payload)) + payload + padding


def _chunks(raw: bytes, path: Path) -> dict[bytes, bytes]:
    if len(raw) < _RIFF_HEADER_BYTES or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        msg = f"{path} is not a RIFF WAVE file"
        raise ProjectStorageError(msg)
    chunks: dict[bytes, bytes] = {}
    offset = _RIFF_HEADER_BYTES
    while offset + _CHUNK_HEADER_BYTES <= len(raw):
        name, size = struct.unpack_from(_CHUNK_HEADER, raw, offset)
        start = offset + _CHUNK_HEADER_BYTES
        if start + size > len(raw):
            msg = f"{path}: chunk {name!r} runs past the end of the file"
            raise ProjectStorageError(msg)
        chunks[name] = raw[start : start + size]
        offset = start + size + size % 2
    return chunks
