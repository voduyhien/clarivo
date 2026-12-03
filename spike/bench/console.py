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

ESTOP_BANNER = (
    "\n"
    "############################################################\n"
    "#  E-STOP: stimulus silenced.                              #\n"
    "#  MUTE CL_Master ON TESIRA BY HAND NOW.                   #\n"
    "#  (No TTP safety connection yet: device-commands-1.3 A.)  #\n"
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
        if sys.platform == "win32":
            import msvcrt  # noqa: PLC0415 - Windows only

            if msvcrt.kbhit():
                msvcrt.getwch()
                return True
            return False
        ready, _, _ = select.select([self._stdin], [], [], 0.0)
        if ready:
            self._stdin.readline()
            return True
        return False

    def _read(self, prompt: str) -> str:
        self._stdout.write(prompt)
        self._stdout.flush()
        return self._stdin.readline()
