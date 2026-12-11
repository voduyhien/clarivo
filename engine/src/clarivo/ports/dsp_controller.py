"""DSP controller port: a Tesira design built from ``docs/spec/tesira-template.md``.

Names are **roles**, never instance tags or protocol strings: the adapter maps a role to its tag
(``CL_Master``, ``CL_ZoneLevel_<k>`` …) and to commands from ``docs/spec/device-protocols.md``
(CLAUDE.md §7). The port is split into small protocols (interface segregation); ``DspController``
gathers them for the adapter that implements them all.

Tesira channel, block and band numbers are **1-based**. Calls block until the device answers.
The E-STOP mute does **not** go through this port: it has its own connection (``emergency``).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from clarivo.domain.room import Room
from clarivo.ports.checks import (
    require_device_number,
    require_finite,
    require_non_negative,
    require_positive,
)
from clarivo.ports.errors import InvalidPortValueError


class LevelRole(Enum):
    """Level blocks of the template, by role."""

    INPUT_GAIN = "input_gain"
    """``CL_InGain``: one channel per lobe input."""
    MASTER = "master"
    """``CL_Master``: the whole voice-lift branch."""
    ZONE_LEVEL = "zone_level"
    """``CL_ZoneLevel_<k>``: numbered by zone."""
    SPEAKER_LEVEL = "speaker_level"
    """``CL_SpkLevel_<j>``: numbered by output channel (B18)."""
    MEASUREMENT_MASTER = "measurement_master"
    """``CL_MeasMaster``: one channel before the router outputs; the E-STOP mute (ADR-0019)."""
    MEASUREMENT_MUTE = "measurement_mute"
    """``CL_MeasMute``: one channel per router output (``MeasurementMuteLayout``, ADR-0019)."""
    LOOPBACK_REFERENCE = "loopback_reference"
    """``CL_LoopbackRef``."""
    TALKER_OUTPUT = "talker_output"
    """``CL_TalkerOut``: the talker simulator."""
    MEASUREMENT_INPUT = "measurement_input"
    """``CL_MeasIn``: the M23 analog input."""


_NUMBERED_ROLES = frozenset({LevelRole.ZONE_LEVEL, LevelRole.SPEAKER_LEVEL})


@dataclass(frozen=True, slots=True)
class LevelPoint:
    """One level block: its role, and its number for numbered blocks.

    Attributes:
        role: Which block.
        index: Zone or output-channel number (1-based) for ``ZONE_LEVEL`` and
            ``SPEAKER_LEVEL``; None for the other roles.
    """

    role: LevelRole
    index: int | None = None

    def __post_init__(self) -> None:
        if self.role in _NUMBERED_ROLES:
            if self.index is None:
                msg = f"{self.role.value} needs a block index"
                raise InvalidPortValueError(msg)
            require_device_number(self.index, f"{self.role.value} index")
        elif self.index is not None:
            msg = f"{self.role.value} is a single block and takes no index, got {self.index}"
            raise InvalidPortValueError(msg)


@dataclass(frozen=True, slots=True)
class CrosspointSetting:
    """One crosspoint of ``CL_Matrix`` (Matrix Mixer with Delay), lobe input to zone output.

    Attributes:
        tesira_input: Matrix input (lobe), 1-based.
        zone_output: Matrix output (zone), 1-based.
        level_db: Crosspoint level, dB.
        delay_ms: Crosspoint delay, ms, >= 0.
        enabled: False for a crosspoint that is off (contributes nothing, decision 1.2-Q3).
    """

    tesira_input: int
    zone_output: int
    level_db: float
    delay_ms: float
    enabled: bool

    def __post_init__(self) -> None:
        require_device_number(self.tesira_input, "tesira_input")
        require_device_number(self.zone_output, "zone_output")
        require_finite(self.level_db, "level_db")
        require_non_negative(self.delay_ms, "delay_ms")


@dataclass(frozen=True, slots=True)
class PeqBand:
    """One band of a parametric EQ block (``CL_ZonePEQ_<k>`` or ``CL_SpkPEQ_<j>``).

    Attributes:
        channel: Channel of the block, 1-based.
        band: Band number, 1-based.
        frequency_hz: Centre frequency, Hz.
        gain_db: Gain, dB.
        q: Quality factor, > 0.
        bypassed: True if the band is bypassed.
    """

    channel: int
    band: int
    frequency_hz: float
    gain_db: float
    q: float
    bypassed: bool

    def __post_init__(self) -> None:
        require_device_number(self.channel, "channel")
        require_device_number(self.band, "band")
        require_positive(self.frequency_hz, "frequency_hz")
        require_finite(self.gain_db, "gain_db")
        require_positive(self.q, "q")


@dataclass(frozen=True, slots=True)
class BandFilter:
    """The voice-lift band of ``CL_InFilter``: a high-pass and a low-pass.

    Attributes:
        highpass_hz: High-pass corner, Hz, > 0.
        lowpass_hz: Low-pass corner, Hz, above the high-pass.
    """

    highpass_hz: float
    lowpass_hz: float

    def __post_init__(self) -> None:
        require_positive(self.highpass_hz, "highpass_hz")
        require_positive(self.lowpass_hz, "lowpass_hz")
        if self.lowpass_hz <= self.highpass_hz:
            msg = f"lowpass_hz {self.lowpass_hz} must be above highpass_hz {self.highpass_hz}"
            raise InvalidPortValueError(msg)


class EqRole(Enum):
    """Parametric EQ blocks of the template, by role."""

    ZONE = "zone"
    """``CL_ZonePEQ_<k>``: numbered by zone (inside G)."""
    SPEAKER = "speaker"
    """``CL_SpkPEQ_<j>``: numbered by output channel (inside S and H)."""


@dataclass(frozen=True, slots=True)
class EqPoint:
    """One parametric EQ block.

    Attributes:
        role: Zone or speaker EQ.
        index: Zone or output-channel number, 1-based.
    """

    role: EqRole
    index: int

    def __post_init__(self) -> None:
        require_device_number(self.index, f"{self.role.value} EQ index")


@dataclass(frozen=True, slots=True)
class DspSnapshot:
    """A handle on DSP settings saved by ``DspSnapshots.take_snapshot``.

    Opaque to the application: what it holds (settings read back, or a device preset) is the
    adapter's choice (decision P9 of task 2.3).

    Attributes:
        snapshot_id: Identifier the adapter gave it; not empty.
    """

    snapshot_id: str

    def __post_init__(self) -> None:
        if not self.snapshot_id:
            msg = "snapshot_id must not be empty"
            raise InvalidPortValueError(msg)


class RouteTarget(Enum):
    """Where ``CL_MeasRouter`` sends the DVS stimulus."""

    NONE = "none"
    """Nothing selected."""
    ZONE = "zone"
    """Into ``CL_ZoneSum_<k>`` (measures S and H)."""
    OUTPUT = "output"
    """Straight to one output channel (line check)."""
    TALKER_SIMULATOR = "talker_simulator"
    """To ``CL_TalkerOut`` (measures D and M)."""


_INDEXED_TARGETS = frozenset({RouteTarget.ZONE, RouteTarget.OUTPUT})


@dataclass(frozen=True, slots=True)
class MeasurementRoute:
    """A selection of the measurement router.

    Attributes:
        target: Where the stimulus goes.
        index: Zone or output-channel number (1-based) for ``ZONE`` and ``OUTPUT``; None
            otherwise.
    """

    target: RouteTarget
    index: int | None = None

    def __post_init__(self) -> None:
        if self.target in _INDEXED_TARGETS:
            if self.index is None:
                msg = f"route to {self.target.value} needs an index"
                raise InvalidPortValueError(msg)
            require_device_number(self.index, f"{self.target.value} index")
        elif self.index is not None:
            msg = f"route to {self.target.value} takes no index, got {self.index}"
            raise InvalidPortValueError(msg)


@dataclass(frozen=True, slots=True)
class MeasurementMuteLayout:
    """Which channel of ``CL_MeasMute`` sits on which output of ``CL_MeasRouter``.

    ``CL_MeasMute`` has one channel per router output (ADR-0019, decision L12 of task 2.6),
    in this order: zones ``1..K`` (into ``CL_ZoneSum_<k>``), then Tesira output channels
    ``1..n`` (line check), then ``CL_TalkerOut``. Only the routed channel is opened, and only
    while its sweep plays; the safe preset mutes every channel, the E-STOP mutes
    ``CL_MeasMaster`` in front of them.

    Attributes:
        n_zones: Zones K of the project.
        n_outputs: Highest Tesira output channel number of the project.
    """

    n_zones: int
    n_outputs: int

    def __post_init__(self) -> None:
        require_device_number(self.n_zones, "n_zones")
        require_device_number(self.n_outputs, "n_outputs")

    @classmethod
    def for_room(cls, room: Room) -> MeasurementMuteLayout:
        """The layout the template asks for in ``room``."""
        outputs = [ch.tesira_output for zone in room.zones for ch in zone.output_channels]
        return cls(len(room.zones), max(outputs, default=0))

    @property
    def n_channels(self) -> int:
        """Channels of ``CL_MeasMute``: every zone, every output and the talker simulator."""
        return self.n_zones + self.n_outputs + 1

    def channel_for(self, route: MeasurementRoute) -> int:
        """The ``CL_MeasMute`` channel (1-based) that carries ``route``.

        Raises:
            InvalidPortValueError: If the route selects nothing or a zone or output the
                project does not have.
        """
        match route.target:
            case RouteTarget.ZONE if route.index is not None and route.index <= self.n_zones:
                return route.index
            case RouteTarget.OUTPUT if route.index is not None and route.index <= self.n_outputs:
                return self.n_zones + route.index
            case RouteTarget.TALKER_SIMULATOR:
                return self.n_channels
            case _:
                msg = f"{route} has no CL_MeasMute channel in {self}"
                raise InvalidPortValueError(msg)


@dataclass(frozen=True, slots=True)
class ChannelMismatch:
    """A template block whose channel count differs from the project.

    The template check reports instance tags as text for the engineer to read; tags never come
    back into a command through this port.

    Attributes:
        tag: Instance tag of the block.
        expected: Channels the project needs.
        found: Channels the block has.
    """

    tag: str
    expected: int
    found: int


@dataclass(frozen=True, slots=True)
class TemplateReport:
    """Result of the template check (step ②).

    Attributes:
        missing_tags: Instance tags the design lacks.
        channel_mismatches: Blocks with the wrong channel count.
    """

    missing_tags: tuple[str, ...] = ()
    channel_mismatches: tuple[ChannelMismatch, ...] = ()

    @property
    def ok(self) -> bool:
        """True if every tag is there with the right channel count."""
        return not self.missing_tags and not self.channel_mismatches


class DspLevels(Protocol):
    """Level and mute of the template's level blocks."""

    def set_level(self, point: LevelPoint, channel: int, level_db: float) -> None:
        """Set a level, dB. A change over 3 dB must come as a ramp (application/ramp)."""
        ...

    def get_level(self, point: LevelPoint, channel: int) -> float:
        """Read a level, dB."""
        ...

    def set_mute(self, point: LevelPoint, channel: int, *, muted: bool) -> None:
        """Mute or unmute a channel of a level block."""
        ...


class DspMatrix(Protocol):
    """Crosspoints of ``CL_Matrix``; read back to compute G (ADR-0010)."""

    def set_crosspoint(self, setting: CrosspointSetting) -> None:
        """Write one crosspoint (level, delay, on/off)."""
        ...

    def read_crosspoints(self) -> tuple[CrosspointSetting, ...]:
        """Read every crosspoint of the matrix."""
        ...


class DspEqualizer(Protocol):
    """Parametric EQ bands and the voice-lift band filter."""

    def set_peq_band(self, point: EqPoint, band: PeqBand) -> None:
        """Write one band of a zone or speaker EQ."""
        ...

    def set_band_filter(self, band: BandFilter) -> None:
        """Write the high-pass and low-pass of ``CL_InFilter``."""
        ...


class MeasurementRouter(Protocol):
    """The measurement router ``CL_MeasRouter``."""

    def route_measurement(self, route: MeasurementRoute) -> None:
        """Select where the DVS stimulus goes."""
        ...


class DspSafeState(Protocol):
    """Return the DSP to its safe state (CLAUDE.md §6)."""

    def restore_safe_state(self) -> None:
        """Recall the safe preset (E1).

        ``CL_Master``, ``CL_MeasMaster`` and every ``CL_MeasMute`` channel muted (ADR-0017,
        ADR-0019).
        """
        ...


class DspSnapshots(Protocol):
    """Save the DSP settings before a measurement and put them back after (CLAUDE.md §6)."""

    def take_snapshot(self) -> DspSnapshot:
        """Save the current settings and return a handle on them."""
        ...

    def restore_snapshot(self, snapshot: DspSnapshot) -> None:
        """Put back the settings saved under ``snapshot``.

        Raises:
            DeviceCommandError: If the snapshot is unknown or the DSP refused it.
        """
        ...


class TemplateChecker(Protocol):
    """Step ②: does the design follow the template."""

    def check_template(self) -> TemplateReport:
        """Check every instance tag and its channel count."""
        ...


class DspController(
    DspLevels,
    DspMatrix,
    DspEqualizer,
    MeasurementRouter,
    DspSafeState,
    DspSnapshots,
    TemplateChecker,
    Protocol,
):
    """Everything the normal Tesira command connection offers."""
