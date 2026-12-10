"""A Tesira that follows ``docs/spec/tesira-template.md``, in memory (task 2.4 PR 3).

``SimDsp`` keeps the state the real DSP would keep and answers the ``DspController`` port the
way a Tesira does: a channel, zone or output the project does not have is refused like a
``-ERR``. The bench simulator (``SimAudioIO``) reads this state on every audio block, so a mute
or a route change acts on the next block.

Modelling choices (decision doc of task 2.4, S3):
- single-channel blocks: ``CL_Master``, ``CL_MeasMaster``, ``CL_LoopbackRef``,
  ``CL_TalkerOut``, ``CL_MeasIn``, and each ``CL_ZoneLevel_<k>`` and ``CL_SpkLevel_<j>``;
- ``CL_MeasMute`` has one channel per router output (``MeasurementMuteLayout``, decision L12 of
  task 2.6); the audio passes only through the channel of the current route;
- ``CL_InGain`` has one channel per Tesira input up to the highest mapped lobe input;
- PEQ bands and the band filter are kept, not applied to the audio (G has no EQ yet, task 4.1);
- it starts in the safe preset: ``CL_Master``, ``CL_MeasMaster`` and every ``CL_MeasMute``
  channel muted (ADR-0017, ADR-0019).
"""

from __future__ import annotations

import copy
import itertools
import math
import threading
from dataclasses import dataclass, field

from clarivo.adapters.sim.errors import InvalidSimulationParameterError
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.domain.room import Room
from clarivo.model.dsp_matrix import Crosspoint, DspMatrixSettings
from clarivo.ports.dsp_controller import (
    BandFilter,
    CrosspointSetting,
    DspSnapshot,
    EqPoint,
    LevelPoint,
    LevelRole,
    MeasurementMuteLayout,
    MeasurementRoute,
    PeqBand,
    RouteTarget,
    TemplateReport,
)
from clarivo.ports.errors import DeviceCommandError, DeviceConnectionError

_SINGLE_CHANNEL = 1
_MASTER = LevelPoint(LevelRole.MASTER)
_MEAS_MASTER = LevelPoint(LevelRole.MEASUREMENT_MASTER)
_MEAS_MUTE = LevelPoint(LevelRole.MEASUREMENT_MUTE)


@dataclass
class _State:
    levels_db: dict[tuple[LevelPoint, int], float] = field(default_factory=dict)
    muted: set[tuple[LevelPoint, int]] = field(default_factory=set)
    crosspoints: dict[tuple[int, int], CrosspointSetting] = field(default_factory=dict)
    peq_bands: dict[tuple[EqPoint, int, int], PeqBand] = field(default_factory=dict)
    band_filter: BandFilter | None = None
    route: MeasurementRoute = field(default_factory=lambda: MeasurementRoute(RouteTarget.NONE))


class SimDsp:
    """In-memory Tesira for one project; thread-safe (the E-STOP mutes from another thread)."""

    def __init__(
        self,
        room: Room,
        *,
        common_latency_ms: float = 0.0,
        template: TemplateReport | None = None,
    ) -> None:
        """Build the DSP the template asks for, for ``room``.

        Args:
            room: The project's room: zones, output channels and the lobe channel map.
            common_latency_ms: Dante receive + Tesira processing latency inside G (ADR-0010).
            template: What ``check_template`` reports; a clean report by default. A test sets
                it to simulate a design that does not follow the template.
        """
        if not (math.isfinite(common_latency_ms) and common_latency_ms >= 0.0):
            msg = f"common_latency_ms must be >= 0, got {common_latency_ms}"
            raise InvalidSimulationParameterError(msg)
        self._room = room
        self._latency_ms = common_latency_ms
        self._template = template or TemplateReport()
        self._zone_ids = tuple(zone.id for zone in room.zones)
        self._outputs = frozenset(
            ch.tesira_output for zone in room.zones for ch in zone.output_channels
        )
        self._lobe_by_input = {e.tesira_input: e.lobe_id for e in room.channel_map.lobe_inputs}
        self._n_inputs = max(self._lobe_by_input, default=0)
        self._meas_mute = MeasurementMuteLayout.for_room(room)
        self._lock = threading.Lock()
        self._state = _State(muted=self._safe_mutes())
        self._snapshots: dict[str, _State] = {}
        self._snapshot_ids = itertools.count(1)

    # --- validation, as the device would answer -ERR -------------------------------------

    def _safe_mutes(self) -> set[tuple[LevelPoint, int]]:
        """``CL_Master``, ``CL_MeasMaster`` and every ``CL_MeasMute`` channel (ADR-0019)."""
        singles = {(_MASTER, _SINGLE_CHANNEL), (_MEAS_MASTER, _SINGLE_CHANNEL)}
        return singles | self._all_channels(_MEAS_MUTE)

    def _all_channels(self, point: LevelPoint) -> set[tuple[LevelPoint, int]]:
        if point.role is LevelRole.MEASUREMENT_MUTE:
            return {(point, ch) for ch in range(1, self._meas_mute.n_channels + 1)}
        return {(point, _SINGLE_CHANNEL)}

    def _check_level(self, point: LevelPoint, channel: int) -> None:
        if point.role is LevelRole.INPUT_GAIN:
            ok = 1 <= channel <= self._n_inputs
        elif point.role is LevelRole.ZONE_LEVEL:
            ok = point.index is not None and point.index <= len(self._zone_ids)
            ok = ok and channel == _SINGLE_CHANNEL
        elif point.role is LevelRole.SPEAKER_LEVEL:
            ok = point.index in self._outputs and channel == _SINGLE_CHANNEL
        elif point.role is LevelRole.MEASUREMENT_MUTE:
            ok = 1 <= channel <= self._meas_mute.n_channels
        else:
            ok = channel == _SINGLE_CHANNEL
        if not ok:
            msg = f"-ERR: {point} has no channel {channel}"
            raise DeviceCommandError(msg)

    def _check_crosspoint(self, tesira_input: int, zone_output: int) -> None:
        if not (1 <= tesira_input <= self._n_inputs and 1 <= zone_output <= len(self._zone_ids)):
            msg = f"-ERR: CL_Matrix has no crosspoint {tesira_input} -> {zone_output}"
            raise DeviceCommandError(msg)

    # --- DspLevels ------------------------------------------------------------------------

    def set_level(self, point: LevelPoint, channel: int, level_db: float) -> None:
        """Set a level, dB (a non-finite level is refused like ``-ERR``)."""
        self._check_level(point, channel)
        if not math.isfinite(level_db):
            msg = f"-ERR: level {level_db!r} dB"
            raise DeviceCommandError(msg)
        with self._lock:
            self._state.levels_db[(point, channel)] = level_db

    def get_level(self, point: LevelPoint, channel: int) -> float:
        """Read a level, dB (0 dB until set)."""
        self._check_level(point, channel)
        with self._lock:
            return self._state.levels_db.get((point, channel), 0.0)

    def set_mute(self, point: LevelPoint, channel: int, *, muted: bool) -> None:
        """Mute or unmute a channel of a level block."""
        self._check_level(point, channel)
        with self._lock:
            if muted:
                self._state.muted.add((point, channel))
            else:
                self._state.muted.discard((point, channel))

    def is_muted(self, point: LevelPoint, channel: int) -> bool:
        """Read a mute (the port has no getter; the simulator and tests need one)."""
        self._check_level(point, channel)
        with self._lock:
            return (point, channel) in self._state.muted

    def gain_db(self, point: LevelPoint, channel: int = _SINGLE_CHANNEL) -> float | None:
        """Level of a channel, or None if it is muted: what the audio path sees."""
        with self._lock:
            if (point, channel) in self._state.muted:
                return None
            return self._state.levels_db.get((point, channel), 0.0)

    # --- DspMatrix ------------------------------------------------------------------------

    def set_crosspoint(self, setting: CrosspointSetting) -> None:
        """Write one crosspoint."""
        self._check_crosspoint(setting.tesira_input, setting.zone_output)
        with self._lock:
            self._state.crosspoints[(setting.tesira_input, setting.zone_output)] = setting

    def read_crosspoints(self) -> tuple[CrosspointSetting, ...]:
        """Read every crosspoint that was written, in input then output order."""
        with self._lock:
            return tuple(self._state.crosspoints[key] for key in sorted(self._state.crosspoints))

    # --- DspEqualizer ---------------------------------------------------------------------

    def set_peq_band(self, point: EqPoint, band: PeqBand) -> None:
        """Keep one PEQ band (not applied to the audio, S3)."""
        known = (
            point.index <= len(self._zone_ids)
            if point.role.value == "zone"
            else (point.index in self._outputs)
        )
        if not known:
            msg = f"-ERR: no EQ block {point}"
            raise DeviceCommandError(msg)
        with self._lock:
            self._state.peq_bands[(point, band.channel, band.band)] = band

    @property
    def peq_bands(self) -> dict[tuple[EqPoint, int, int], PeqBand]:
        """PEQ bands written so far, keyed by block, channel and band."""
        with self._lock:
            return dict(self._state.peq_bands)

    def set_band_filter(self, band: BandFilter) -> None:
        """Keep the voice-lift band filter (not applied to the audio, S3)."""
        with self._lock:
            self._state.band_filter = band

    # --- MeasurementRouter ----------------------------------------------------------------

    def route_measurement(self, route: MeasurementRoute) -> None:
        """Select where the DVS stimulus goes."""
        if route.target is RouteTarget.ZONE and (route.index or 0) > len(self._zone_ids):
            msg = f"-ERR: no zone {route.index}"
            raise DeviceCommandError(msg)
        if route.target is RouteTarget.OUTPUT and route.index not in self._outputs:
            msg = f"-ERR: no output {route.index}"
            raise DeviceCommandError(msg)
        with self._lock:
            self._state.route = route

    @property
    def route(self) -> MeasurementRoute:
        """The current measurement route."""
        with self._lock:
            return self._state.route

    # --- DspSafeState and DspSnapshots ----------------------------------------------------

    def restore_safe_state(self) -> None:
        """Recall the safe preset: mute ``CL_Master``, ``CL_MeasMaster``, all ``CL_MeasMute``."""
        with self._lock:
            self._state.muted.update(self._safe_mutes())

    def take_snapshot(self) -> DspSnapshot:
        """Save the whole state."""
        snapshot_id = f"sim-snapshot-{next(self._snapshot_ids)}"
        with self._lock:
            self._snapshots[snapshot_id] = copy.deepcopy(self._state)
        return DspSnapshot(snapshot_id)

    def restore_snapshot(self, snapshot: DspSnapshot) -> None:
        """Put back a saved state.

        Raises:
            DeviceCommandError: If the snapshot was never taken here.
        """
        with self._lock:
            saved = self._snapshots.get(snapshot.snapshot_id)
            if saved is None:
                msg = f"-ERR: unknown snapshot {snapshot.snapshot_id!r}"
                raise DeviceCommandError(msg)
            self._state = copy.deepcopy(saved)

    # --- TemplateChecker ------------------------------------------------------------------

    def check_template(self) -> TemplateReport:
        """Report the template check configured at construction."""
        return self._template

    # --- simulator only -------------------------------------------------------------------

    def mute_from_safety_connection(self, point: LevelPoint) -> None:
        """Mute every channel of a block for ``SimEmergencyMute`` (same lock as every call)."""
        with self._lock:
            self._state.muted.update(self._all_channels(point))

    @property
    def measurement_mute_layout(self) -> MeasurementMuteLayout:
        """The channels of ``CL_MeasMute`` in this project (L12)."""
        return self._meas_mute

    def measurement_gain_db(self) -> float | None:
        """Gain of the stimulus through ``CL_MeasMaster`` and the routed ``CL_MeasMute`` channel.

        None if either is muted or nothing is routed (ADR-0019).
        """
        with self._lock:
            route = self._state.route
            if route.target is RouteTarget.NONE:
                return None
            keys = (
                (_MEAS_MASTER, _SINGLE_CHANNEL),
                (_MEAS_MUTE, self._meas_mute.channel_for(route)),
            )
            if any(key in self._state.muted for key in keys):
                return None
            return sum(self._state.levels_db.get(key, 0.0) for key in keys)

    @property
    def voice_lift_open(self) -> bool:
        """True when ``CL_Master`` is unmuted, so the loop through G and H is closed."""
        return self.gain_db(LevelPoint(LevelRole.MASTER)) is not None

    def matrix_settings(self) -> DspMatrixSettings:
        """G's settings as read back over TTP (ADR-0010), by lobe and zone ids.

        A muted input or zone leaves its crosspoints out (``model/dsp_matrix``). ``CL_Master``'s
        mute is not part of G: check ``voice_lift_open``.
        """
        with self._lock:
            state = copy.deepcopy(self._state)
        input_gain = LevelPoint(LevelRole.INPUT_GAIN)
        crosspoints: dict[tuple[ZoneId, LobeId], Crosspoint] = {}
        for (tesira_input, zone_output), setting in state.crosspoints.items():
            lobe_id = self._lobe_by_input.get(tesira_input)
            zone_point = LevelPoint(LevelRole.ZONE_LEVEL, zone_output)
            if (
                not setting.enabled
                or lobe_id is None
                or (input_gain, tesira_input) in state.muted
                or (zone_point, _SINGLE_CHANNEL) in state.muted
            ):
                continue
            zone_id = self._zone_ids[zone_output - 1]
            crosspoints[(zone_id, lobe_id)] = Crosspoint(setting.level_db, setting.delay_ms)
        return DspMatrixSettings(
            crosspoints=crosspoints,
            input_gain_db={
                lobe_id: state.levels_db.get((input_gain, tesira_input), 0.0)
                for tesira_input, lobe_id in self._lobe_by_input.items()
            },
            master_db=state.levels_db.get((LevelPoint(LevelRole.MASTER), _SINGLE_CHANNEL), 0.0),
            zone_level_db={
                zone_id: state.levels_db.get(
                    (LevelPoint(LevelRole.ZONE_LEVEL, k), _SINGLE_CHANNEL), 0.0
                )
                for k, zone_id in enumerate(self._zone_ids, start=1)
            },
            common_latency_ms=self._latency_ms,
        )


class SimEmergencyMute:
    """The dedicated safety connection, muting the same ``SimDsp`` (ADR-0017)."""

    def __init__(self, dsp: SimDsp, *, connected: bool = True) -> None:
        """Wrap ``dsp``; ``connected=False`` simulates a lost safety connection."""
        self._dsp = dsp
        self.connected = connected

    def _mute(self, role: LevelRole) -> None:
        if not self.connected:
            msg = "simulated safety connection is down"
            raise DeviceConnectionError(msg)
        self._dsp.mute_from_safety_connection(LevelPoint(role))

    def mute_voice_lift(self) -> None:
        """Mute ``CL_Master``."""
        self._mute(LevelRole.MASTER)

    def mute_measurement(self) -> None:
        """Mute ``CL_MeasMaster``: one command for every measurement path (ADR-0019)."""
        self._mute(LevelRole.MEASUREMENT_MASTER)
