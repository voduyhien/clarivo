#!/usr/bin/env python3
"""Claude Code PostToolUse hook: format + lint every edited Python file in engine/.

Reads the hook payload (JSON) from stdin. If the edited file is a .py file under engine/,
runs `ruff format` and `ruff check --fix` on it. Remaining lint errors are reported back to
Claude (exit code 2 + stderr) so it fixes them immediately.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0

    file_path = payload.get("tool_input", {}).get("file_path")
    if not file_path or not file_path.endswith(".py"):
        return 0

    project_dir = Path(os.environ.get("CLAUDE_PROJECT_DIR", ".")).resolve()
    engine_dir = project_dir / "engine"
    target = Path(file_path).resolve()
    if engine_dir not in target.parents:
        return 0

    rel = str(target.relative_to(engine_dir))
    subprocess.run(
        ["uv", "run", "ruff", "format", rel],
        cwd=engine_dir,
        capture_output=True,
        check=False,
    )
    result = subprocess.run(
        ["uv", "run", "ruff", "check", "--fix", rel],
        cwd=engine_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        sys.stderr.write(f"ruff found issues in {rel}:\n{result.stdout}\n{result.stderr}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
