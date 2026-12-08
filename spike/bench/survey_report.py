"""Vietnamese Markdown report of the MXA920 survey (task 1.4), for docs/bench/."""

from __future__ import annotations

from datetime import datetime

from bench.analysis import NOISE_EVENT_RISE_DB
from bench.survey_analysis import (
    BUDGET_STEP_DB,
    REPEATABILITY_LIMIT_DB,
    ScenarioSummary,
    SurveyAnalysis,
)


def survey_report(analysis: SurveyAnalysis, *, started: datetime) -> str:
    """Format the survey analysis; see ``bench.survey_analysis`` for the definitions."""
    low, high = analysis.band_hz
    reference = analysis.scenarios[0].name
    lines = [
        f"# Khảo sát MXA920 — {started:%Y-%m-%d %H:%M}",
        "",
        f"- Băng: {low:g}-{high:g} Hz, theo dải 1/3 octave; chỉ tính các lobe (không tính M23).",
        f"- Tham chiếu: kịch bản `{reference}`.",
        "- Độ lặp = max - min của |H| giữa các lần đo trong cùng kịch bản. Tiêu chí cổng: P95 trên "
        f"mọi (lobe, zone, dải) <= {REPEATABILITY_LIMIT_DB:g} dB (đề xuất, chờ anh chốt 1.4-Q1).",
        "- Lặp băng hẹp: cùng độ trải nhưng theo từng bin FFT, không làm mượt. Giá trị max bị chi "
        "phối bởi các điểm lõm sâu của H (mức gần nhiễu), nên chỉ để tham khảo; P95 mới có nghĩa.",
        "- |ΔH| = mức dải trung bình của kịch bản - của tham chiếu.",
        "- Δ biên = biên ổn định nhỏ nhất trong từng dải, với G tham chiếu (mọi điểm giao 0 dB, "
        "không delay), trừ biên trung bình của tham chiếu. Âm = biên giảm. Với G đều, biên "
        "đúng bằng -20·log10 |Σ H| (tổng đồng pha mọi đường lobe x zone): không phụ thuộc mức "
        "gain, thấy cả thay đổi pha tương đối, nhưng khác trọng số của G mix-minus thật "
        '(task 1.5 tính lại). Cột "Δ biên xấu nhất" lấy lần đo và dải xấu nhất.',
        "- H_k ghép từ lần đo k của từng zone; các zone đo lần lượt, không đồng thời.",
        "",
        "## Tổng hợp",
        "",
        "| Kịch bản | Mức (dBFS) | Số lần | Lặp P95 / max (dB) | Lặp băng hẹp P95 / max (dB) "
        "| abs(ΔH) P95 / max (dB) | Δ biên xấu nhất (dB @ Hz) | PNR trung vị (dB) | Ngân sách "
        f"| Lặp <= {REPEATABILITY_LIMIT_DB:g} dB |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    lines += [_summary_row(s) for s in analysis.scenarios]
    lines += ["", "## Ngân sách bất định (đề xuất)", ""]
    if analysis.budget_db is None:
        lines.append("- Không có kịch bản nào được tính vào ngân sách.")
    else:
        counted = ", ".join(f"`{s.name}`" for s in analysis.scenarios if s.in_budget)
        lines.append(
            f"- **{analysis.budget_db:g} dB**: abs(Δ biên) lớn nhất trên {counted}, làm tròn lên "
            f"bội {BUDGET_STEP_DB:g} dB. Đây là đề xuất (chờ anh chốt 1.4-Q2); Δ biên tính với "
            "G đều, task 1.5 tính lại với 3 cấu hình G thật."
        )
    lines += ["", "## Lần đo nghi có tiếng động", ""]
    lines += _noise_event_lines(analysis)
    lines += ["", "## Chi tiết theo lobe x zone", ""]
    for summary in analysis.scenarios:
        lines += _detail_section(summary)
    return "\n".join(lines) + "\n"


def _summary_row(s: ScenarioSummary) -> str:
    change = "-" if s.change_max_db is None else f"{s.change_p95_db:.2f} / {s.change_max_db:.2f}"
    return (
        f"| `{s.name}` | {s.level_dbfs:.1f} | {s.n_runs} "
        f"| {s.repeat_third_p95_db:.2f} / {s.repeat_third_max_db:.2f} "
        f"| {s.repeat_narrow_p95_db:.2f} / {s.repeat_narrow_max_db:.2f} | {change} "
        f"| {s.margin_change_max_db:+.2f} @ {s.margin_change_at_hz:.0f} | {s.pnr_median_db:.1f} "
        f"| {'có' if s.in_budget else 'không'} | {'ĐẠT' if s.repeatable else 'KHÔNG ĐẠT'} |"
    )


def _detail_section(s: ScenarioSummary) -> list[str]:
    lines = [
        f"### `{s.name}`",
        "",
        "| Lobe | Zone | Lặp P95 (dB) | abs(ΔH) max (dB) |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {d.lobe} | {d.zone} | {d.repeat_p95_db:.2f} "
        f"| {'-' if d.change_max_db is None else f'{d.change_max_db:.2f}'} |"
        for d in s.details
    ]
    lines.append("")
    return lines


def _noise_event_lines(analysis: SurveyAnalysis) -> list[str]:
    events = [(s.name, e) for s in analysis.scenarios for e in s.noise_events]
    if not events:
        return [
            "- Không có lần đo nào có đỉnh bản ghi cao hơn các lần khác "
            f"> {NOISE_EVENT_RISE_DB:g} dB."
        ]
    lines = [
        f"Đỉnh bản ghi cao hơn trung vị các lần khác > {NOISE_EVENT_RISE_DB:g} dB dù mức phát như "
        "nhau: có thể có tiếng động lọt vào. Chỉ là cảnh báo; số liệu không bị loại. Nên đo lại "
        "kịch bản đó. Tiếng động nhỏ hơn sweep không bị phát hiện.",
        "",
    ]
    lines += [
        f"- `{name}`: {e.lobe} x {e.zone}, lần {e.run}: đỉnh bản ghi cao hơn các lần khác "
        f"{e.rise_db:.1f} dB."
        for name, e in events
    ]
    return lines
