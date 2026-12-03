"""Optional native dependencies install and stay contained on every CI platform (decision C21).

* ``sounddevice`` (PortAudio) is imported only inside ``adapters/audio_dvs`` and ``spike/``, and
  only lazily inside a function, so machines without PortAudio still run every other test.
* CI must prove PortAudio and ``pyroomacoustics`` load on Ubuntu, macOS and Windows. Locally a
  missing PortAudio skips that one test; with ``CLARIVO_REQUIRE_PORTAUDIO=1`` (set in CI) it fails.
"""

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

ENGINE_DIR = Path(__file__).resolve().parents[2]
SOURCE_DIR = ENGINE_DIR / "src" / "clarivo"
SPIKE_DIR = ENGINE_DIR.parent / "spike"
AUDIO_ADAPTER_DIR = SOURCE_DIR / "adapters" / "audio_dvs"
REQUIRE_PORTAUDIO_ENV = "CLARIVO_REQUIRE_PORTAUDIO"
# Importing every engine module in a fresh interpreter takes well under a second.
SUBPROCESS_TIMEOUT_S = 60


def _sounddevice_imports(path: Path) -> list[tuple[int, bool]]:
    """Return (line, is_lazy) for every ``sounddevice`` import; lazy = inside a function."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    in_function = {
        id(child)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        for child in ast.walk(node)
    }
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules = [node.module or ""]
        else:
            continue
        if any(module.split(".")[0] == "sounddevice" for module in modules):
            found.append((node.lineno, id(node) in in_function))
    return sorted(found)


def test_sounddevice_only_in_the_audio_adapter() -> None:
    offenders = [
        path.relative_to(SOURCE_DIR)
        for path in SOURCE_DIR.rglob("*.py")
        if AUDIO_ADAPTER_DIR not in path.parents and _sounddevice_imports(path)
    ]

    assert offenders == []


def test_sounddevice_imported_lazily() -> None:
    allowed = [*AUDIO_ADAPTER_DIR.rglob("*.py"), *SPIKE_DIR.rglob("*.py")]

    eager = [
        (str(path), line)
        for path in allowed
        for line, lazy in _sounddevice_imports(path)
        if not lazy
    ]

    assert eager == []


def test_lazy_import_detector_sees_both_forms(tmp_path: Path) -> None:
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import sounddevice\n"
        "from sounddevice import play\n"
        "def record():\n"
        "    import sounddevice as sd\n"
        "    return sd\n",
        encoding="utf-8",
    )

    assert _sounddevice_imports(sample) == [(1, False), (2, False), (4, True)]


def test_importing_the_engine_never_loads_sounddevice() -> None:
    script = (
        "import importlib, pkgutil, sys\n"
        "import clarivo\n"
        "for info in pkgutil.walk_packages(clarivo.__path__, 'clarivo.'):\n"
        "    importlib.import_module(info.name)\n"
        "print('sounddevice' in sys.modules)\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=True,
        timeout=SUBPROCESS_TIMEOUT_S,
    )

    assert result.stdout.strip() == "False"


def test_portaudio_loads() -> None:
    try:
        import sounddevice  # noqa: PLC0415 - the lazy import is the point of this test
    except OSError as error:  # sounddevice raises OSError when the PortAudio library is missing
        if os.environ.get(REQUIRE_PORTAUDIO_ENV) == "1":
            pytest.fail(f"PortAudio is required here but did not load: {error}")
        pytest.skip(f"PortAudio not installed: {error}")

    assert sounddevice.get_portaudio_version()[0] > 0


def test_pyroomacoustics_installs() -> None:
    import pyroomacoustics  # noqa: PLC0415 - optional 'sim' extra, kept out of module import

    assert pyroomacoustics.__version__
