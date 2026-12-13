"""The engine as the desktop shell starts it: token from the environment, port on stdout."""

import asyncio
import json
import os
import subprocess
import sys

from websockets.asyncio.client import connect

from clarivo.cli.engine import TOKEN_ENV

TOKEN = "e" * 32
WAIT_S = 20.0


def _start(env: dict[str, str]) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-c", "import sys; from clarivo.cli.engine import main; sys.exit(main())"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def test_the_engine_serves_the_api_on_the_port_it_prints() -> None:
    engine = _start({**os.environ, TOKEN_ENV: TOKEN})
    try:
        assert engine.stdout is not None
        ready = json.loads(engine.stdout.readline())

        async def talk() -> dict[str, object]:
            async with connect(f"ws://127.0.0.1:{ready['port']}") as ws:
                login = {"jsonrpc": "2.0", "id": 1, "method": "auth.local"}
                await ws.send(json.dumps({**login, "params": {"token": TOKEN}}))
                await ws.recv()
                await ws.send(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "estop.status"}))
                answer: dict[str, object] = json.loads(await ws.recv())
                return answer

        answer = asyncio.run(asyncio.wait_for(talk(), WAIT_S))
        assert answer["result"] == {"tripped": False, "reason": None}
    finally:
        engine.terminate()
        _, stderr = engine.communicate(timeout=WAIT_S)
    assert TOKEN not in stderr


def test_without_a_token_the_engine_refuses_to_start() -> None:
    env = {k: v for k, v in os.environ.items() if k != TOKEN_ENV}
    engine = _start(env)
    _, stderr = engine.communicate(timeout=WAIT_S)

    assert engine.returncode == 2
    assert TOKEN_ENV in stderr
