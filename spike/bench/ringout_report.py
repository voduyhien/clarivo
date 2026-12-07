"""Markdown report of a ring-out run (``validation-<date>``; Vietnamese, for docs/bench/).

One row per ring-out: both predictions, what was measured, the interval the true threshold lies
in given the detector's bias, and the gate verdict against each prediction. Which prediction the
gate uses is PENDING-DECISION(task-1.5, Q2); the report shows both until Hiển decides.
"""

from __future__ import annotations

import enum
import json
import math
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from bench.ringout import RingoutResult
from clarivo.model.ringout import RingPrediction

# Phase 1 gate (docs/phases): prediction within 2 dB of the measured threshold, at the right
# frequency within 1/12 octave.
GATE_LEVEL_DB: Final = 2.0
GATE_FREQUENCY_OCTAVES: Final = 1 / 12
# The detector can trip up to 0.9 dB under the true threshold, on the build-up of the resonance
# after a gain step (worst case seen on the simulated 1x1 loop; engine feedback_detector
# docstring; none seen on the MIMO loop). A statistic, not a bound.
DETECTOR_EARLY_DB: Final = 0.9
# It can trip late by up to two steps: the step that crosses the threshold, plus one more when
# the loop then grows too slowly (a few dB/s just above threshold) to be seen within one dwell.
# Worst cases seen: 0.7 dB on the 1x1 loop, 0.95 dB on the MIMO loop, both with 0.5 dB steps.
DETECTOR_LATE_STEPS: Final = 2


def detector_late_db(step_db: float) -> float:
    """How far over the true threshold CL_Master can be when the detector trips."""
    return DETECTOR_LATE_STEPS * step_db


class RingoutBench(enum.Enum):
    """Where the ring-out ran; the report says what its results can prove."""

    SIMULATED = "simulated"
    SCARLETT = "scarlett"


_BENCH_NOTES: Final = {
    RingoutBench.SIMULATED: (
        "> **Vòng giả lập.** H và G của vòng chính là H và G dùng để dự đoán, nên đây là "
        "phép tự kiểm của toàn chuỗi (dự đoán, bộ dò, quy trình), **không** phải bằng "
        "chứng cho cổng Phase 1."
    ),
    RingoutBench.SCARLETT: (
        "> **Vòng phần mềm trên Scarlett** (mic → PC → loa → phòng → mic). H và trễ khứ hồi "
        "đo trong cùng stream ngay trước ring-out. Âm thanh thật, nhưng không có MXA920 và "
        "Tesira, nên **không** phải bằng chứng cho cổng Phase 1 (ADR-0002)."
    ),
}

_NO_FIGURE: Final = "—"
RESULTS_FILE: Final = "ringout.json"


def level_error_db(result: RingoutResult, prediction: RingPrediction) -> float:
    """Measured CL_Master at the trip minus the predicted threshold; nan without a ring."""
    return result.master_db - prediction.master_db if result.rang else math.nan


def frequency_error_octaves(result: RingoutResult, prediction: RingPrediction) -> float:
    """``log2(f_measured / f_predicted)``; nan without a measured frequency."""
    if result.detection is None or not math.isfinite(result.detection.frequency_hz):
        return math.nan
    return math.log2(result.detection.frequency_hz / prediction.frequency_hz)


def passes_gate(result: RingoutResult, prediction: RingPrediction) -> bool:
    """Level within ``GATE_LEVEL_DB`` and frequency within ``GATE_FREQUENCY_OCTAVES``.

    A ring-out without a ring, or without a measured frequency (a ceiling trip), fails: the gate
    cannot be shown to pass.
    """
    level = level_error_db(result, prediction)
    octaves = frequency_error_octaves(result, prediction)
    return abs(level) <= GATE_LEVEL_DB and abs(octaves) <= GATE_FREQUENCY_OCTAVES


def _prediction(p: RingPrediction) -> str:
    if math.isinf(p.master_db):
        return "không hú"
    return f"{p.master_db:+.1f} dB @ {p.frequency_hz:.0f} Hz"


def _measured(result: RingoutResult) -> str:
    if not result.rang or result.detection is None:
        return f"không hú tới {result.master_db:+.1f} dB"
    frequency = result.detection.frequency_hz
    where = f"{frequency:.0f} Hz" if math.isfinite(frequency) else "? Hz"
    return f"{result.master_db:+.1f} dB @ {where} ({result.detection.kind.value})"


def _interval(result: RingoutResult, step_db: float) -> str:
    if not result.rang:
        return f"> {result.master_db:+.1f} dB"
    low = result.master_db - detector_late_db(step_db)
    high = result.master_db + DETECTOR_EARLY_DB
    return f"[{low:+.1f}; {high:+.1f}] dB"


def _signed(value: float, unit: str, digits: int = 1) -> str:
    return _NO_FIGURE if math.isnan(value) else f"{value:+.{digits}f} {unit}"


def _verdict(result: RingoutResult, prediction: RingPrediction) -> str:
    return "ĐẠT" if passes_gate(result, prediction) else "**KHÔNG ĐẠT**"


def ringout_report(
    results: Sequence[RingoutResult],
    *,
    started: datetime,
    bench: RingoutBench,
    step_db: float,
    notes: Sequence[str] = (),
) -> str:
    """Format the validation report of a ring-out run.

    Args:
        results: The ring-outs, in order.
        started: Time stamp of the run.
        bench: Where it ran.
        step_db: CL_Master step, for the interval of the true threshold.
        notes: Extra bullet lines about the bench (e.g. the measured round trip).
    """
    lines = [
        f"# Kiểm chứng ngưỡng hú (task 1.5) — {started:%Y-%m-%d %H:%M}",
        "",
        _BENCH_NOTES[bench],
        "",
        *(f"- {note}" for note in notes),
    ]
    lines += [
        f"- Cổng: lệch mức ≤ {GATE_LEVEL_DB:g} dB và lệch tần số ≤ 1/12 octave.",
        "- Dự đoán ρ: biên `−20·log10 ρ(L_z)` (ADR-0010). Dự đoán Nyquist: chỗ một trị riêng "
        "đi qua +1 (có xét pha). Cổng so với dự đoán nào: chờ anh chốt (Q2).",
        f"- Khoảng ngưỡng thật: [trip − {detector_late_db(step_db):g}; trip + "
        f"{DETECTOR_EARLY_DB:g}] dB: bộ dò có thể trip trễ tới {DETECTOR_LATE_STEPS} bước "
        f"({step_db:g} dB mỗi bước) và sớm tới {DETECTOR_EARLY_DB:g} dB (đo trên vòng giả lập; "
        "thống kê, không phải giới hạn).",
        "",
        "| Cấu hình | Lobe mở | Dự đoán ρ | Dự đoán Nyquist | Đo (CL_Master lúc trip) "
        "| Ngưỡng thật trong | Δ mức (ρ) | Δ mức (Nyquist) | Δ tần số (Nyquist) "
        "| Cổng theo ρ | Cổng theo Nyquist |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| `{r.config}` | {', '.join(r.open_lobes)} | {_prediction(r.rho)} "
            f"| {_prediction(r.nyquist)} | {_measured(r)} | {_interval(r, step_db)} "
            f"| {_signed(level_error_db(r, r.rho), 'dB')} "
            f"| {_signed(level_error_db(r, r.nyquist), 'dB')} "
            f"| {_signed(frequency_error_octaves(r, r.nyquist), 'oct', 3)} "
            f"| {_verdict(r, r.rho)} | {_verdict(r, r.nyquist)} |"
        )
    n_rho = sum(passes_gate(r, r.rho) for r in results)
    n_nyquist = sum(passes_gate(r, r.nyquist) for r in results)
    lines += [
        "",
        f"Đạt cổng: {n_rho}/{len(results)} theo ρ, {n_nyquist}/{len(results)} theo Nyquist.",
        "",
    ]
    return "\n".join(lines)


def save_results(results: Sequence[RingoutResult], *, out_dir: Path) -> Path:
    """Write the results as JSON next to the report; return the file."""

    def prediction(p: RingPrediction) -> dict[str, Any]:
        return {"master_db": p.master_db, "frequency_hz": p.frequency_hz}

    rows = [
        {
            "config": r.config,
            "open_lobes": list(r.open_lobes),
            "rho": prediction(r.rho),
            "nyquist": prediction(r.nyquist),
            "rang": r.rang,
            "master_db": r.master_db,
            "detection": None
            if r.detection is None
            else {
                "kind": r.detection.kind.value,
                "channel": r.detection.channel,
                "frequency_hz": r.detection.frequency_hz,
                "level_dbfs": r.detection.level_dbfs,
            },
        }
        for r in results
    ]
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / RESULTS_FILE
    # json writes inf and nan as the JavaScript literals; Python reads them back.
    path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    return path
