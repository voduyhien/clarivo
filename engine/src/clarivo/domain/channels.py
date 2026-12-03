"""Speaker zones, Tesira output channels and the lobe -> Tesira input map (decision B18).

An output channel feeds one or more loudspeakers (several on one 70/100 V line, for example);
a zone is one or more output channels. A loudspeaker belongs to a zone through its channel.
Cross-object rules (duplicate Tesira numbers across zones, speakers in no zone) are reported by
room validation, not raised here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, NewType
from uuid import UUID

from clarivo.domain.devices import LobeId, SpeakerId
from clarivo.domain.errors import InvalidLayoutError

ZoneId = NewType("ZoneId", UUID)

# Tesira channel numbers are 1-based.
FIRST_TESIRA_CHANNEL: Final = 1


def _require_channel_number(number: int, what: str) -> None:
    if number < FIRST_TESIRA_CHANNEL:
        msg = f"{what} must be >= {FIRST_TESIRA_CHANNEL}, got {number}"
        raise InvalidLayoutError(msg)


@dataclass(frozen=True, slots=True)
class OutputChannel:
    """A Tesira output channel and the loudspeakers it feeds.

    Attributes:
        tesira_output: Tesira output channel number (1-based).
        speaker_ids: Loudspeakers on this channel; at least one, no repeats.
    """

    tesira_output: int
    speaker_ids: tuple[SpeakerId, ...]

    def __post_init__(self) -> None:
        _require_channel_number(self.tesira_output, "tesira_output")
        if not self.speaker_ids:
            msg = f"output {self.tesira_output} feeds no loudspeaker"
            raise InvalidLayoutError(msg)
        if len(set(self.speaker_ids)) != len(self.speaker_ids):
            msg = f"output {self.tesira_output} lists the same loudspeaker twice"
            raise InvalidLayoutError(msg)

    @property
    def is_shared(self) -> bool:
        """True if several loudspeakers share this channel; line check is then manual (B18)."""
        return len(self.speaker_ids) > 1


@dataclass(frozen=True, slots=True)
class SpeakerZone:
    """A group of loudspeakers driven by one matrix output (ADR-0011).

    Attributes:
        id: Stable identifier.
        name: Name shown to the engineer.
        output_channels: Tesira output channels of the zone; at least one, distinct numbers.
    """

    id: ZoneId
    name: str
    output_channels: tuple[OutputChannel, ...]

    def __post_init__(self) -> None:
        if not self.output_channels:
            msg = f"zone {self.name!r} has no output channel"
            raise InvalidLayoutError(msg)
        numbers = [channel.tesira_output for channel in self.output_channels]
        if len(set(numbers)) != len(numbers):
            msg = f"zone {self.name!r} lists the same Tesira output twice"
            raise InvalidLayoutError(msg)

    @property
    def speaker_ids(self) -> tuple[SpeakerId, ...]:
        """All loudspeakers of the zone, in channel order."""
        return tuple(sid for channel in self.output_channels for sid in channel.speaker_ids)


@dataclass(frozen=True, slots=True)
class LobeInput:
    """One lobe's Tesira input channel.

    Attributes:
        lobe_id: The lobe.
        tesira_input: Tesira input channel number (1-based).
    """

    lobe_id: LobeId
    tesira_input: int

    def __post_init__(self) -> None:
        _require_channel_number(self.tesira_input, "tesira_input")


@dataclass(frozen=True, slots=True)
class ChannelMap:
    """Which Tesira input each lobe arrives on. Stored in the project, never hard-coded.

    Attributes:
        lobe_inputs: One entry per mapped lobe; a lobe appears at most once.
    """

    lobe_inputs: tuple[LobeInput, ...] = ()

    def __post_init__(self) -> None:
        lobe_ids = [entry.lobe_id for entry in self.lobe_inputs]
        if len(set(lobe_ids)) != len(lobe_ids):
            msg = "channel map lists the same lobe twice"
            raise InvalidLayoutError(msg)

    def input_for(self, lobe_id: LobeId) -> int | None:
        """Return the Tesira input of ``lobe_id``, or None if it is not mapped yet."""
        return next((e.tesira_input for e in self.lobe_inputs if e.lobe_id == lobe_id), None)

    def with_lobe_input(self, lobe_id: LobeId, tesira_input: int) -> ChannelMap:
        """Return a new map with ``lobe_id`` on ``tesira_input`` (replacing any earlier entry)."""
        kept = tuple(e for e in self.lobe_inputs if e.lobe_id != lobe_id)
        return ChannelMap((*kept, LobeInput(lobe_id, tesira_input)))
