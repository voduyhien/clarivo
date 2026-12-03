"""Integration tests for the ``clarivo-plan`` command (Room -> SVG floor plan)."""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from clarivo.cli.plan import TEMPLATES, main

ALL_NAMES = [
    "classroom",
    "meeting-room",
    "u-table",
    "round-table",
    "auditorium",
    "auditorium-tiered",
    "training-room",
]


def test_lists_the_six_templates_and_the_tiered_variant() -> None:
    assert list(TEMPLATES) == ALL_NAMES


def test_exports_all_templates(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out_dir = tmp_path / "plans"

    assert main(["--all", "--out-dir", str(out_dir)]) == 0

    written = sorted(p.name for p in out_dir.iterdir())
    assert written == sorted(f"{name}.svg" for name in ALL_NAMES)
    for path in out_dir.iterdir():
        assert ET.parse(path).getroot().tag == "{http://www.w3.org/2000/svg}svg"
    assert str(out_dir / "classroom.svg") in capsys.readouterr().out


def test_exports_chosen_templates_in_imperial(tmp_path: Path) -> None:
    assert main(["round-table", "--out-dir", str(tmp_path), "--imperial"]) == 0

    svg = (tmp_path / "round-table.svg").read_text(encoding="utf-8")
    assert "19' 8-1/4\"" in svg  # 6.00 m room side


@pytest.mark.parametrize(
    "argv", [["--out-dir", "x"], ["no-such-room", "--out-dir", "x"], ["classroom"]]
)
def test_rejects_bad_arguments(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(argv)

    assert exit_info.value.code == 2
