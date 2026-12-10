"""The operator at the bench: instructions, confirmations and the keyboard E-STOP.

Tesira and the MXA920 are set by hand in task 1.3 (no TTP command is VERIFIED yet), so the
scripts tell the operator what to set and wait for Enter. Nothing plays without an explicit
"y" (spike/README.md). While a stimulus plays, any key press followed by Enter (POSIX) or any
key (Windows) trips the E-STOP.
"""

from __future__ import annotations

import select
import sys
from typing import Protocol, TextIO

# What to do by hand on Tesira after an E-STOP or an error, per command. There is no TTP safety
# connection yet (docs/bench/device-commands-1.3.md group A), so the DVS side goes silent by
# itself and Tesira is put in a safe state by the operator. The H/S stimulus enters at
# CL_ZoneSum through CL_MeasRouter, after CL_Master, so muting CL_Master does not silence it:
# ADR-0017/0019: the E-STOP mutes CL_Master and CL_MeasMaster (the measurement path).
SAFE_STATE_STEPS = {
    "measure-h": (
        "Mute CL_MeasMaster và CL_Master (ADR-0019). File bàn thử chưa có CL_MeasMaster: "
        "bỏ chọn mọi đầu ra của CL_MeasRouter."
    ),
    "survey": (
        "Mute CL_MeasMaster và CL_Master (ADR-0019). File bàn thử chưa có CL_MeasMaster: "
        "bỏ chọn mọi đầu ra của CL_MeasRouter. Sau đó trả MXA920 về cấu hình voice lift: "
        "IntelliMix (AGC, NR, automix) tắt/bypass trên mọi lobe."
    ),
    "measure-g": "Mute CL_Master, rồi mute CL_GTestTap và cho CL_GTestIn chọn lại lobe.",
    "ringout": (
        "Mute CL_Master. Trước khi mở lại, lùi CL_Master về master* - 10 dB (task 1.5, Q7)."
    ),
}


def safe_state_banner(command: str, *, reason: str) -> str:
    """Banner shown after an E-STOP or an error: the stimulus is off, Tesira is set by hand."""
    return (
        "\n############################################################\n"
        f"#  {reason}\n"
        "#  Kích thích từ DVS đã im.\n"
        "#  TRÊN TESIRA, LÀM BẰNG TAY NGAY:\n"
        f"#  {SAFE_STATE_STEPS[command]}\n"
        "#  (Chưa có kết nối TTP an toàn: device-commands-1.3 nhóm A.)\n"
        "############################################################\n"
    )


def software_loop_banner(*, reason: str) -> str:
    """Banner after an E-STOP or an error of the Scarlett software loop (no Tesira involved)."""
    return (
        "\n############################################################\n"
        f"#  {reason}\n"
        "#  Vòng hồi tiếp chạy trong phần mềm: loa đã im ở block kế tiếp.\n"
        "#  Nếu loa vẫn kêu: vặn nhỏ núm Monitor hoặc tắt loa.\n"
        "############################################################\n"
    )


class Operator(Protocol):
    """Talks to the person at the bench."""

    def say(self, text: str) -> None:
        """Show a line of text."""
        ...

    def wait(self, instruction: str) -> None:
        """Show an instruction for a manual setting and wait until it is done."""
        ...

    def confirm(self, question: str) -> bool:
        """Ask a yes/no question; only an explicit yes returns True."""
        ...

    def poll_estop(self) -> bool:
        """Return True if the operator pressed the E-STOP key since the last poll."""
        ...


class ConsoleOperator:
    """Operator on a terminal (``input()`` for answers, polling for the E-STOP key)."""

    def __init__(self, *, stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> None:
        """Use the given streams (the process's terminal by default)."""
        self._stdin = stdin
        self._stdout = stdout

    def say(self, text: str) -> None:
        """Write a line to the terminal."""
        self._stdout.write(text + "\n")
        self._stdout.flush()

    def wait(self, instruction: str) -> None:
        """Show an instruction and wait for Enter."""
        self.say(instruction)
        self._read("  -> Enter khi xong: ")

    def confirm(self, question: str) -> bool:
        """Ask a question; only ``y`` or ``yes`` counts as yes."""
        answer = self._read(f"{question} [y/N] ").strip().lower()
        return answer in {"y", "yes"}

    def poll_estop(self) -> bool:
        """Non-blocking check for a key press; consumes the pressed line or key."""
        # if/else rather than an early return: mypy exempts the other branch of a platform check
        # from the unreachable warning, but not code that follows it.
        if sys.platform == "win32":
            import msvcrt  # noqa: PLC0415 - Windows only

            pressed = msvcrt.kbhit()
            if pressed:
                msvcrt.getwch()
        else:
            ready, _, _ = select.select([self._stdin], [], [], 0.0)
            pressed = bool(ready)
            if pressed:
                self._stdin.readline()
        return pressed

    def _read(self, prompt: str) -> str:
        self._discard_typed_ahead()
        self._stdout.write(prompt)
        self._stdout.flush()
        return self._stdin.readline()

    def _discard_typed_ahead(self) -> None:
        """Drop keys typed before the prompt, so a stray Enter cannot skip an instruction."""
        if not self._stdin.isatty():
            return
        if sys.platform == "win32":
            import msvcrt  # noqa: PLC0415 - Windows only

            while msvcrt.kbhit():
                msvcrt.getwch()
        else:
            import termios  # noqa: PLC0415 - POSIX only

            termios.tcflush(self._stdin.fileno(), termios.TCIFLUSH)
