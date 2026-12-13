"""Write the golden file of the current stored format (task 3.2).

Run only when FORMAT_VERSION was raised on purpose, with a migration for the older files::

    uv run python tests/data/serialization/make_golden.py

It refuses to overwrite an existing golden file: old versions are kept, never edited.
"""

import json
import sys
import uuid
from pathlib import Path

from clarivo.application.serialization import FORMAT_VERSION, to_json
from clarivo.domain.templates import classroom


def main() -> int:
    """Write ``classroom_v<FORMAT_VERSION>.json`` next to this script."""
    target = Path(__file__).parent / f"classroom_v{FORMAT_VERSION}.json"
    if target.exists():
        sys.stderr.write(f"{target.name} exists; golden files are never rewritten\n")
        return 1
    ids = iter(range(1, 100_000))
    room = classroom(new_id=lambda: uuid.UUID(int=next(ids)))
    text = json.dumps(to_json(room), indent=1, ensure_ascii=False, allow_nan=False) + "\n"
    target.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
