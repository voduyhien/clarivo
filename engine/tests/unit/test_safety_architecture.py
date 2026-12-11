"""Every sound path goes through the SafetyGuard (CLAUDE.md §6): checked on the source code.

``StimulusSource`` is a structural Protocol, so the ports cannot name ``GuardedStimulus`` (review
of task 2.3, D1). This test closes the gap by convention: only the listed modules may call the
audio port or unmute a DSP block.
"""

import ast
from pathlib import Path

import pytest

SOURCE_ROOT = Path(__file__).resolve().parents[2] / "src" / "clarivo"

# Method name -> the only modules (relative to clarivo/) allowed to call it.
ALLOWED_CALLERS = {
    "play_and_record": {"application/guarded_audio.py"},
    # Records only, plays nothing; the noise floor runs with CL_MeasMaster, CL_MeasMute and
    # CL_Master muted.
    "monitor": {"application/feedback_watch.py", "application/noise_floor.py"},
}
# set_mute(..., muted=False) is a step change; only the ramped unmute may do it.
UNMUTE_ALLOWED = {"application/ramp.py"}
# Adapters implement the ports and may call their own device APIs by these names.
EXEMPT_PREFIXES = ("adapters/",)


def _calls(path: Path) -> list[ast.Call]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [node for node in ast.walk(tree) if isinstance(node, ast.Call)]


def _modules() -> list[tuple[str, Path]]:
    return [
        (path.relative_to(SOURCE_ROOT).as_posix(), path)
        for path in sorted(SOURCE_ROOT.rglob("*.py"))
        if not path.relative_to(SOURCE_ROOT).as_posix().startswith(EXEMPT_PREFIXES)
    ]


@pytest.mark.parametrize("method", sorted(ALLOWED_CALLERS))
def test_audio_port_is_called_only_by_the_guarded_modules(method: str) -> None:
    offenders = [
        relative
        for relative, path in _modules()
        for call in _calls(path)
        if isinstance(call.func, ast.Attribute)
        and call.func.attr == method
        and relative not in ALLOWED_CALLERS[method]
    ]
    assert offenders == [], f"{method}() called outside {ALLOWED_CALLERS[method]}"


def test_only_the_ramped_unmute_unmutes() -> None:
    offenders = [
        relative
        for relative, path in _modules()
        for call in _calls(path)
        if isinstance(call.func, ast.Attribute)
        and call.func.attr == "set_mute"
        and any(
            kw.arg == "muted" and not (isinstance(kw.value, ast.Constant) and kw.value.value)
            for kw in call.keywords
        )
        and relative not in UNMUTE_ALLOWED
    ]
    assert offenders == [], f"set_mute(muted=False) outside {UNMUTE_ALLOWED}"


def test_the_scan_sees_the_allowed_callers() -> None:
    # Guards the test itself: a renamed module would make the checks above pass vacuously.
    found = {
        relative
        for relative, path in _modules()
        for call in _calls(path)
        if isinstance(call.func, ast.Attribute)
        and call.func.attr in {"play_and_record", "monitor", "set_mute"}
    }
    assert found >= {"application/guarded_audio.py", "application/feedback_watch.py"}
    assert "application/ramp.py" in found
