"""Every Tesira Text Protocol string Clarivo sends, in one table (CLAUDE.md §7).

Only commands listed in ``docs/spec/device-protocols.md``. All are still **TO VERIFY** on the bench
(Phase 1): the attribute names, the line ending and whether the server echoes the command are
not yet checked on a real Tesira. Instance tags follow ``docs/spec/tesira-template.md``.
"""

from __future__ import annotations

from typing import Final

# Instance tags of the template (docs/spec/tesira-template.md).
MASTER_TAG: Final = "CL_Master"
MEASUREMENT_MASTER_TAG: Final = "CL_MeasMaster"
# Both are single-channel Level blocks.
SINGLE_CHANNEL: Final = 1

# device-protocols.md, "Mute": `CL_SpkLevel_3 set mute 1 true`. TO VERIFY.
MUTE: Final = "{tag} set mute {channel} true"
# A command ends with a line feed. TO VERIFY.
LINE_END: Final = "\n"
# Answers (device-protocols.md): "+OK", possibly followed by a value; errors start with "-ERR".
OK_PREFIX: Final = "+OK"
ERROR_PREFIX: Final = "-ERR"


def mute_command(tag: str, channel: int = SINGLE_CHANNEL) -> str:
    """The TTP line that mutes ``channel`` of the Level block ``tag`` (TO VERIFY)."""
    return MUTE.format(tag=tag, channel=channel)
