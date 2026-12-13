"""The API's JSON Schema, for the UI to generate its TypeScript types from (task 3.2).

One document: every method (access, summary, parameter and result schemas), every notification,
and the shared ``$defs``. It is built from the same type hints the server decodes with, and a
test checks that the committed copy (``SCHEMA_PATH``) is current, so the UI and the engine cannot
drift apart. Regenerate with ``uv run clarivo-schema`` from ``engine/``.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

from clarivo.api import catalog
from clarivo.api.methods import MethodSpec
from clarivo.application.serialization import FORMAT_VERSION, JsonObject, json_schema_bundle

# Relative to the repository root.
SCHEMA_PATH: Final = Path("ui") / "schema" / "clarivo-api.schema.json"
# From engine/, where the tools run.
_DEFAULT_TARGET: Final = Path("..") / SCHEMA_PATH
_SCHEMA_DIALECT: Final = "https://json-schema.org/draft/2020-12/schema"

API_METHODS: Final[tuple[MethodSpec[Any, Any], ...]] = (*catalog.SERVER_METHODS,)


def api_schema() -> JsonObject:
    """The schema document of every method and notification."""
    roots: dict[str, object] = {}
    for spec in API_METHODS:
        roots[f"{spec.name}/params"] = spec.params
        roots[f"{spec.name}/result"] = spec.result
    for name, params in catalog.NOTIFICATIONS.items():
        roots[f"{name}/notification"] = params
    refs, defs = json_schema_bundle(roots)
    methods: JsonObject = {
        spec.name: {
            "summary": spec.summary,
            "access": spec.access.value,
            "params": refs[f"{spec.name}/params"],
            "result": refs[f"{spec.name}/result"],
        }
        for spec in sorted(API_METHODS, key=lambda s: s.name)
    }
    notifications: JsonObject = {
        name: {"params": refs[f"{name}/notification"]} for name in sorted(catalog.NOTIFICATIONS)
    }
    return {
        "$schema": _SCHEMA_DIALECT,
        "title": "Clarivo engine API (JSON-RPC 2.0 over WebSocket)",
        "x-format-version": FORMAT_VERSION,
        "methods": methods,
        "notifications": notifications,
        "$defs": defs,
    }


def render() -> str:
    """The schema as the committed file holds it."""
    return json.dumps(api_schema(), ensure_ascii=False, indent=2) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """Write the schema, or with ``--check`` say whether the file is current.

    Returns:
        0 on success; 1 if ``--check`` found the file missing or different.
    """
    parser = argparse.ArgumentParser(prog="clarivo-schema", description=__doc__)
    parser.add_argument("target", nargs="?", type=Path, default=_DEFAULT_TARGET)
    parser.add_argument("--check", action="store_true", help="compare, do not write")
    args = parser.parse_args(argv)
    target: Path = args.target
    text = render()
    if args.check:
        try:
            current = target.read_text(encoding="utf-8")
        except OSError:
            current = None
        if current is None or json.loads(current) != json.loads(text):
            print(f"{target} is not current; run clarivo-schema", file=sys.stderr)  # noqa: T201
            return 1
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return 0
