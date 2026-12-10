"""``clarivo-analyze``: ISO 3382-1 parameters of an impulse response stored as a WAV file.

Usage::

    clarivo-analyze room.wav
    clarivo-analyze room.wav --bands third --channel 1 --json
    clarivo-analyze room.wav --sti --speech-dba 60 --noise-dbspl 45,40,35,30,25,20,15

Prints EDT, T20, T30, curvature, C50, C80, D50 and INR per octave (63 Hz - 8 kHz) or one-third
octave (50 Hz - 10 kHz) band. A value the measurement cannot support is shown as "—" with its
reason in the notes. Reading the WAV file is done here, in ``cli``, never in the pure core.

Units: times in s, C50 and C80 in dB, INR in dB; D50 is shown in % in the table and as a ratio
0..1 in the ``--json`` output.

``--sti`` adds the STI by the indirect method (IEC 60268-16, male speech). The speech level at
the listener is ``--speech-dba``, default 60 dBA: the ADR-0012 reference (normal effort at
1 m), taken on purpose as the level at the listener, since a bare IR carries no distance or
gain. The background noise is ``--noise-dbspl``: seven octave levels 125 Hz - 8 kHz in dB SPL,
default none, so that the STI reflects the reverberation of the file only.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import numpy as np
from numpy.typing import NDArray
from scipy.io import wavfile

from clarivo.dsp.bands import Band, octave_bands, third_octave_bands
from clarivo.dsp.errors import DspError
from clarivo.dsp.filterbank import MAX_UPPER_EDGE_OF_FS
from clarivo.dsp.room_acoustics import BandParameters, Estimate, RoomAcousticsResult, analyse_ir
from clarivo.dsp.sti import N_STI_BANDS, male_speech_band_levels_dbspl, sti_indirect

# Default band ranges (task 2.1 plan, open question A5).
OCTAVE_RANGE_HZ: Final = (63.0, 8_000.0)
THIRD_OCTAVE_RANGE_HZ: Final = (50.0, 10_000.0)
# Full-scale values of the integer WAV sample formats scipy returns (24-bit files arrive as
# left-justified int32).
_INT_FULL_SCALE: Final = {np.dtype(np.int16): 2.0**15, np.dtype(np.int32): 2.0**31}
_UINT8_MIDPOINT: Final = 128.0
_EXIT_OK: Final = 0
_EXIT_ERROR: Final = 1
_EXIT_USAGE: Final = 2
_MISSING: Final = "—"
# ADR-0012: normal vocal effort, 60 dBA at 1 m, is the reference speech level.
DEFAULT_SPEECH_DBA: Final = 60.0


@dataclass(frozen=True, slots=True)
class _Column:
    heading: str
    attribute: str
    scale: float
    decimals: int


_COLUMNS: Final = (
    _Column("EDT s", "edt_s", 1.0, 2),
    _Column("T20 s", "t20_s", 1.0, 2),
    _Column("T30 s", "t30_s", 1.0, 2),
    _Column("Curv %", "curvature_percent", 1.0, 1),
    _Column("C50 dB", "c50_db", 1.0, 1),
    _Column("C80 dB", "c80_db", 1.0, 1),
    _Column("D50 %", "d50", 100.0, 0),
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="clarivo-analyze",
        description="ISO 3382-1 room-acoustic parameters of an impulse response WAV file.",
    )
    parser.add_argument("wav", type=Path, help="impulse response (any WAV sample format)")
    parser.add_argument(
        "--bands", choices=("octave", "third"), default="octave", help="band set (default octave)"
    )
    parser.add_argument("--channel", type=int, default=0, help="channel to analyse, from 0")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    parser.add_argument("--sti", action="store_true", help="add the STI (indirect method)")
    parser.add_argument(
        "--speech-dba",
        type=_finite_float,
        default=None,
        help=f"speech level at the listener for --sti, dBA (default {DEFAULT_SPEECH_DBA:g})",
    )
    parser.add_argument(
        "--noise-dbspl",
        type=_band_levels,
        default=None,
        help="background noise for --sti: 7 comma-separated octave levels 125 Hz-8 kHz, dB SPL",
    )
    return parser


def _finite_float(text: str) -> float:
    try:
        value = float(text)
    except ValueError as error:
        msg = f"not a number: {text!r}"
        raise argparse.ArgumentTypeError(msg) from error
    if not math.isfinite(value):
        msg = f"must be a finite number, got {text!r}"
        raise argparse.ArgumentTypeError(msg)
    return value


def _band_levels(text: str) -> tuple[float, ...]:
    values = tuple(_finite_float(part) for part in text.split(","))
    if len(values) != N_STI_BANDS:
        msg = f"need {N_STI_BANDS} levels (125 Hz - 8 kHz), got {len(values)}"
        raise argparse.ArgumentTypeError(msg)
    return values


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command; return the process exit code (0 ok, 1 file error, 2 usage error).

    Args:
        argv: Arguments without the program name; None to read ``sys.argv``.

    Raises:
        SystemExit: With code 2 when argparse rejects the arguments (it exits rather than
            returning).
    """
    parser = _parser()
    args = parser.parse_args(argv)
    if not args.sti and (args.speech_dba is not None or args.noise_dbspl is not None):
        parser.error("--speech-dba and --noise-dbspl need --sti")
    path: Path = args.wav
    try:
        fs_hz, data = wavfile.read(path)
    except (OSError, ValueError) as error:
        sys.stderr.write(f"clarivo-analyze: cannot read {path}: {error}\n")
        return _EXIT_ERROR
    samples = wav_to_float(data)
    n_channels = 1 if samples.ndim == 1 else samples.shape[1]
    if not 0 <= args.channel < n_channels:
        sys.stderr.write(f"clarivo-analyze: channel {args.channel} not in 0..{n_channels - 1}\n")
        return _EXIT_USAGE
    ir = samples if samples.ndim == 1 else samples[:, args.channel]
    bands, notes = supported_bands(args.bands, float(fs_hz))
    if not bands:
        sys.stderr.write(f"clarivo-analyze: {path}: no band fits a sample rate of {fs_hz} Hz\n")
        return _EXIT_ERROR
    try:
        result = analyse_ir(np.ascontiguousarray(ir), fs_hz=float(fs_hz), bands=bands)
    except DspError as error:
        sys.stderr.write(f"clarivo-analyze: {path}: {error}\n")
        return _EXIT_ERROR
    sti = _sti(np.ascontiguousarray(ir), float(fs_hz), args) if args.sti else None
    if args.json:
        report = _report(path, args.channel, result, notes)
        if sti is not None:
            report["sti"] = sti
        sys.stdout.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
    else:
        sys.stdout.write(_table(path, args.channel, result, notes, sti))
    return _EXIT_OK


def _sti(ir: NDArray[np.float64], fs_hz: float, args: argparse.Namespace) -> dict[str, object]:
    speech_dba = DEFAULT_SPEECH_DBA if args.speech_dba is None else float(args.speech_dba)
    noise = None if args.noise_dbspl is None else list(args.noise_dbspl)
    entry: dict[str, object] = {"speech_dba": speech_dba, "noise_dbspl": noise}
    try:
        result = sti_indirect(
            ir,
            fs_hz=fs_hz,
            speech_band_dbspl=male_speech_band_levels_dbspl(speech_dba),
            noise_band_dbspl=None if noise is None else np.array(noise, dtype=np.float64),
        )
    except DspError as error:
        entry.update(value=None, reason=str(error), mti=None)
    else:
        entry.update(value=result.sti, reason=None, mti=[float(v) for v in result.mti])
    return entry


def wav_to_float(data: NDArray[np.generic]) -> NDArray[np.float64]:
    """WAV samples as floats with full scale at 1.0.

    Args:
        data: Samples as ``scipy.io.wavfile.read`` returns them (uint8, int16, int32 or float).

    Returns:
        The samples scaled so that digital full scale is 1.0.
    """
    if data.dtype in _INT_FULL_SCALE:
        return data.astype(np.float64) / _INT_FULL_SCALE[data.dtype]
    if data.dtype == np.uint8:
        return (data.astype(np.float64) - _UINT8_MIDPOINT) / _UINT8_MIDPOINT
    return data.astype(np.float64)


def supported_bands(kind: str, fs_hz: float) -> tuple[tuple[Band, ...], list[str]]:
    """The default bands of one kind that the filter bank accepts at this sample rate.

    Args:
        kind: ``"octave"`` or ``"third"``.
        fs_hz: Sample rate.

    Returns:
        The bands kept, and one note per band left out.
    """
    if kind == "octave":
        candidates = octave_bands(*OCTAVE_RANGE_HZ)
    else:
        candidates = third_octave_bands(*THIRD_OCTAVE_RANGE_HZ)
    # The filter bank refuses bands above this edge (resampler roll-off near Nyquist).
    max_upper_hz = MAX_UPPER_EDGE_OF_FS * fs_hz
    kept = tuple(b for b in candidates if b.upper_hz <= max_upper_hz)
    notes = [
        f"{b.center_hz:.0f} Hz band left out: its upper edge {b.upper_hz:.0f} Hz is above "
        f"{max_upper_hz:.0f} Hz ({MAX_UPPER_EDGE_OF_FS:g} of the sample rate); "
        "use a higher sample rate"
        for b in candidates
        if b not in kept
    ]
    return kept, notes


def _estimates(entry: BandParameters) -> list[tuple[_Column, Estimate]]:
    return [(column, getattr(entry, column.attribute)) for column in _COLUMNS]


def _report(
    path: Path, channel: int, result: RoomAcousticsResult, notes: list[str]
) -> dict[str, object]:
    bands = []
    for entry in result.bands:
        band: dict[str, object] = {"center_hz": entry.band.center_hz, "inr_db": entry.inr_db}
        for column, estimate in _estimates(entry):
            band[column.attribute] = {"value": estimate.value, "reason": estimate.reason}
        bands.append(band)
    return {
        "file": path.name,
        "channel": channel,
        "fs_hz": result.fs_hz,
        "onset_s": result.onset_s,
        "bands": bands,
        "notes": notes,
    }


def _table(
    path: Path,
    channel: int,
    result: RoomAcousticsResult,
    notes: list[str],
    sti: dict[str, object] | None = None,
) -> str:
    lines = [
        f"{path.name} · channel {channel} · {result.fs_hz:.0f} Hz · "
        f"onset {result.onset_s * 1_000.0:.2f} ms",
        "".join([f"{'Band Hz':>9}", *(f"{c.heading:>9}" for c in _COLUMNS), f"{'INR dB':>9}"]),
    ]
    reasons = list(notes)
    for entry in result.bands:
        cells = [f"{entry.band.center_hz:>9.0f}"]
        for column, estimate in _estimates(entry):
            if estimate.value is None:
                cells.append(f"{_MISSING:>9}")
                name = column.heading.split()[0]
                reasons.append(f"{name} @ {entry.band.center_hz:.0f} Hz: {estimate.reason}")
            else:
                cells.append(f"{estimate.value * column.scale:>9.{column.decimals}f}")
        inr = _MISSING if entry.inr_db is None else f"{entry.inr_db:.1f}"
        cells.append(f"{inr:>9}")
        lines.append("".join(cells))
    if sti is not None:
        noise = "no noise" if sti["noise_dbspl"] is None else "with the given noise"
        context = f"(male speech {sti['speech_dba']:g} dBA, {noise})"
        if isinstance(sti["value"], float):
            lines.append(f"STI {sti['value']:.2f} {context}")
        else:
            lines.append(f"STI {_MISSING} {context}")
            reasons.append(f"STI: {sti['reason']}")
    if reasons:
        lines.append("Notes:")
        lines.extend(f"  {reason}" for reason in reasons)
    return "\n".join(lines) + "\n"


if __name__ == "__main__":  # pragma: no cover - thin script entry
    raise SystemExit(main())
