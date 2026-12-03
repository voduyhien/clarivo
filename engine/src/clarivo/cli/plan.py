"""``clarivo-plan``: export room templates as SVG floor plans.

Usage::

    clarivo-plan --all --out-dir /tmp/plans
    clarivo-plan classroom auditorium-tiered --out-dir plans --imperial

There is no project file yet (ADR-0008 lands later), so the rooms come from the built-in
templates. Writing files is done here, in ``cli``, never in the pure core.
"""

from __future__ import annotations

import argparse
import functools
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from clarivo.cli.plan_svg import room_to_svg
from clarivo.domain.room import Room
from clarivo.domain.templates import (
    auditorium,
    classroom,
    group_training_room,
    long_table_meeting_room,
    round_table_room,
    u_table_room,
)
from clarivo.domain.units import UnitSystem

TEMPLATES: Final[dict[str, Callable[[], Room]]] = {
    "classroom": classroom,
    "meeting-room": long_table_meeting_room,
    "u-table": u_table_room,
    "round-table": round_table_room,
    "auditorium": auditorium,
    "auditorium-tiered": functools.partial(auditorium, tiered=True),
    "training-room": group_training_room,
}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="clarivo-plan", description="Export room templates as SVG floor plans."
    )
    parser.add_argument(
        "templates", nargs="*", metavar="TEMPLATE", help=f"one of: {', '.join(TEMPLATES)}"
    )
    parser.add_argument("--all", action="store_true", help="export every template")
    parser.add_argument("--out-dir", type=Path, required=True, help="folder for the .svg files")
    parser.add_argument("--imperial", action="store_true", help="label lengths in feet-inches")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command; return the process exit code.

    Args:
        argv: Arguments without the program name; None to read ``sys.argv``.

    Raises:
        SystemExit: With code 2 on bad arguments (argparse).
    """
    parser = _parser()
    args = parser.parse_args(argv)
    names: list[str] = list(TEMPLATES) if args.all else args.templates
    if not names:
        parser.error("name at least one TEMPLATE or pass --all")
    unknown = [name for name in names if name not in TEMPLATES]
    if unknown:
        parser.error(
            f"unknown template(s): {', '.join(unknown)}; choose from {', '.join(TEMPLATES)}"
        )
    unit_system = UnitSystem.IMPERIAL if args.imperial else UnitSystem.METRIC
    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        path = out_dir / f"{name}.svg"
        path.write_text(room_to_svg(TEMPLATES[name](), unit_system=unit_system), encoding="utf-8")
        sys.stdout.write(f"{path}\n")
    return 0


if __name__ == "__main__":  # pragma: no cover - thin script entry
    raise SystemExit(main())
