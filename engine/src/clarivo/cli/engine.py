"""``clarivo-engine``: the engine as the desktop shell runs it (ADR-0003, task 3.2).

The shell makes a random token, starts this with the token in ``CLARIVO_API_TOKEN`` (never on
the command line, which other programs can read) and gives the same token to its UI. Once the
API listens, one JSON line ``{"port": N}`` on stdout tells the shell where. The API listens on
127.0.0.1 only; LAN mode is switched on from the UI (CLAUDE.md §6).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import sys
from collections.abc import Sequence
from typing import Final

from clarivo.bootstrap import ApiSettings, run_api

TOKEN_ENV: Final = "CLARIVO_API_TOKEN"
# Exit code for a bad start (argparse uses the same).
_USAGE_ERROR: Final = 2


def main(argv: Sequence[str] | None = None) -> int:
    """Serve the API until stopped.

    Returns:
        0 after a stop; 2 if the token is missing or too short.
    """
    parser = argparse.ArgumentParser(prog="clarivo-engine", description=__doc__)
    parser.add_argument("--port", type=int, default=0, help="loopback port; 0 picks a free one")
    args = parser.parse_args(argv)
    token = os.environ.get(TOKEN_ENV, "")
    try:
        settings = ApiSettings(local_token=token, port=args.port)
    except ValueError as error:
        print(f"clarivo-engine: {TOKEN_ENV}: {error}", file=sys.stderr)  # noqa: T201
        return _USAGE_ERROR

    def announce(port: int) -> None:
        print(json.dumps({"port": port}), flush=True)  # noqa: T201 - the shell reads this line

    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run_api(settings, on_ready=announce))
    return 0
