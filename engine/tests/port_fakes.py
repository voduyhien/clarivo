"""In-memory fakes of the ports, for application tests only (task 2.3).

Not simulators: the TCP device simulators come with task 2.4 (``adapters/sim``). Each fake is
assigned to its Protocol at the bottom of this file, so mypy checks that it conforms.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from clarivo.domain.room import Project, ProjectId
from clarivo.ports.audio import AudioIO, BlockCallback, PlayRecordRequest, Recording, StimulusSource
from clarivo.ports.cancellation import CancelToken, Progress, ProgressCallback
from clarivo.ports.clock import Clock
from clarivo.ports.dsp_controller import (
    BandFilter,
    CrosspointSetting,
    DspController,
    DspSnapshot,
    EqPoint,
    LevelPoint,
    MeasurementRoute,
    PeqBand,
    TemplateReport,
)
from clarivo.ports.emergency import EmergencyMute
from clarivo.ports.errors import DeviceCommandError, DeviceConnectionError, ProjectNotFoundError
from clarivo.ports.mic_array import LobeReading, MicArrayController
from clarivo.ports.repository import ProjectRepository


class FakeClock:
    """Manual time: ``sleep_s`` advances it at once and records the duration."""

    def __init__(self, start_s: float = 0.0) -> None:
        self.now_s = start_s
        self.sleeps_s: list[float] = []

    def monotonic_s(self) -> float:
        return self.now_s

    def sleep_s(self, duration_s: float, cancel: CancelToken) -> None:
        cancel.raise_if_cancelled()
        self.sleeps_s.append(duration_s)
        self.now_s += duration_s


class RealClock:
    """The system monotonic clock, for timing tests."""

    def monotonic_s(self) -> float:
        return time.monotonic()

    def sleep_s(self, duration_s: float, cancel: CancelToken) -> None:
        if cancel.wait(duration_s):
            cancel.raise_if_cancelled()


@dataclass
class FakeDsp:
    """Records every call in order; ``fail_on`` makes one method raise a connection error."""

    calls: list[tuple[str, object]] = field(default_factory=list)
    levels: dict[tuple[LevelPoint, int], float] = field(default_factory=dict)
    crosspoints: dict[tuple[int, int], CrosspointSetting] = field(default_factory=dict)
    template: TemplateReport = field(default_factory=TemplateReport)
    fail_on: str | None = None
    snapshots: dict[
        str, tuple[dict[tuple[LevelPoint, int], float], dict[tuple[int, int], CrosspointSetting]]
    ] = field(default_factory=dict)

    def _record(self, name: str, value: object) -> None:
        if self.fail_on == name:
            msg = f"fake DSP lost while calling {name}"
            raise DeviceConnectionError(msg)
        self.calls.append((name, value))

    def set_level(self, point: LevelPoint, channel: int, level_db: float) -> None:
        self._record("set_level", (point, channel, level_db))
        self.levels[(point, channel)] = level_db

    def get_level(self, point: LevelPoint, channel: int) -> float:
        self._record("get_level", (point, channel))
        return self.levels.get((point, channel), 0.0)

    def set_mute(self, point: LevelPoint, channel: int, *, muted: bool) -> None:
        self._record("set_mute", (point, channel, muted))

    def set_crosspoint(self, setting: CrosspointSetting) -> None:
        self._record("set_crosspoint", setting)
        self.crosspoints[(setting.tesira_input, setting.zone_output)] = setting

    def read_crosspoints(self) -> tuple[CrosspointSetting, ...]:
        self._record("read_crosspoints", None)
        return tuple(self.crosspoints.values())

    def set_peq_band(self, point: EqPoint, band: PeqBand) -> None:
        self._record("set_peq_band", (point, band))

    def set_band_filter(self, band: BandFilter) -> None:
        self._record("set_band_filter", band)

    def route_measurement(self, route: MeasurementRoute) -> None:
        self._record("route_measurement", route)

    def restore_safe_state(self) -> None:
        self._record("restore_safe_state", None)

    def take_snapshot(self) -> DspSnapshot:
        self._record("take_snapshot", None)
        snapshot = DspSnapshot(f"snapshot-{len(self.calls)}")
        self.snapshots[snapshot.snapshot_id] = (dict(self.levels), dict(self.crosspoints))
        return snapshot

    def restore_snapshot(self, snapshot: DspSnapshot) -> None:
        self._record("restore_snapshot", snapshot)
        if snapshot.snapshot_id not in self.snapshots:
            msg = f"fake DSP has no snapshot {snapshot.snapshot_id!r}"
            raise DeviceCommandError(msg)
        levels, crosspoints = self.snapshots[snapshot.snapshot_id]
        self.levels, self.crosspoints = dict(levels), dict(crosspoints)

    def check_template(self) -> TemplateReport:
        self._record("check_template", None)
        return self.template


class FakeMuter:
    """Safety connection: records each mute with ``time.monotonic()``.

    ``failures`` makes the next calls raise; ``always_fail`` names mutes that never succeed;
    ``delay_s`` simulates the network round trip; ``hang`` blocks every call until released.
    """

    def __init__(
        self,
        *,
        failures: int = 0,
        delay_s: float = 0.0,
        always_fail: frozenset[str] = frozenset(),
    ) -> None:
        self.sent: list[tuple[str, float]] = []
        self.attempts: list[tuple[str, float]] = []
        self.failures = failures
        self.delay_s = delay_s
        self.always_fail = always_fail
        self.hang = threading.Event()
        self.hang.set()
        self._lock = threading.Lock()

    def _send(self, name: str) -> None:
        self.hang.wait()
        if self.delay_s:
            time.sleep(self.delay_s)
        with self._lock:
            self.attempts.append((name, time.monotonic()))
            if name in self.always_fail or self.failures > 0:
                if name not in self.always_fail:
                    self.failures -= 1
                msg = f"fake safety connection lost while sending {name}"
                raise DeviceConnectionError(msg)
            self.sent.append((name, time.monotonic()))

    def mute_voice_lift(self) -> None:
        self._send("voice_lift")

    def mute_measurement(self) -> None:
        self._send("measurement")


@dataclass
class FakeMicArray:
    """Fixed lobes; records the measurement mode."""

    lobes: tuple[LobeReading, ...] = ()
    measurement_mode: list[bool] = field(default_factory=list)

    def read_lobes(self) -> tuple[LobeReading, ...]:
        return self.lobes

    def set_measurement_mode(self, *, enabled: bool) -> None:
        self.measurement_mode.append(enabled)


@dataclass
class InMemoryProjectRepository:
    """Projects in a dict."""

    projects: dict[ProjectId, Project] = field(default_factory=dict)

    def load(self, project_id: ProjectId) -> Project:
        try:
            return self.projects[project_id]
        except KeyError as error:
            msg = f"no project {project_id}"
            raise ProjectNotFoundError(msg) from error

    def save(self, project: Project) -> None:
        self.projects[project.id] = project

    def list_projects(self) -> tuple[Project, ...]:
        return tuple(self.projects.values())


@dataclass(frozen=True, slots=True)
class OutputBlock:
    """One block handed to the fake device: when, and its peak."""

    handed_at_s: float
    peak: float


class FakeAudioIO:
    """Loopback sound card: every recorded input is the played output.

    With ``realtime`` the blocks are paced at the true block rate on the calling thread, like a
    device callback, so an E-STOP from another thread is seen at the next block. Each block's
    hand-out time is logged in ``output_log`` for the timing tests.
    """

    def __init__(
        self,
        *,
        fs_hz: float = 48_000.0,
        block_frames: int = 256,
        output_latency_s: float = 0.005,
        realtime: bool = False,
        fail_after_blocks: int | None = None,
        monitor_blocks: Iterable[NDArray[np.float64]] = (),
    ) -> None:
        self._fs_hz = fs_hz
        self._block_frames = block_frames
        self._output_latency_s = output_latency_s
        self.realtime = realtime
        self.fail_after_blocks = fail_after_blocks
        self._monitor_blocks: Iterator[NDArray[np.float64]] = iter(monitor_blocks)
        self.output_log: list[OutputBlock] = []
        self.started = threading.Event()
        self.requests: list[PlayRecordRequest] = []

    @property
    def fs_hz(self) -> float:
        return self._fs_hz

    @property
    def block_frames(self) -> int:
        return self._block_frames

    @property
    def output_latency_s(self) -> float:
        return self._output_latency_s

    def _pace(self, start_s: float, index: int) -> None:
        if self.realtime:
            delay_s = start_s + index * self._block_frames / self._fs_hz - time.monotonic()
            if delay_s > 0.0:
                time.sleep(delay_s)

    def play_and_record(
        self,
        request: PlayRecordRequest,
        source: StimulusSource,
        *,
        cancel: CancelToken,
        progress: ProgressCallback,
    ) -> Recording:
        self.requests.append(request)
        tail_blocks = int(np.ceil(request.tail_s * self._fs_hz / self._block_frames))
        blocks: list[NDArray[np.float64]] = []
        start_s = time.monotonic()
        index = 0
        remaining_tail = tail_blocks
        while True:
            cancel.raise_if_cancelled()
            if self.fail_after_blocks is not None and index >= self.fail_after_blocks:
                msg = "fake sound card stopped delivering blocks"
                raise DeviceConnectionError(msg)
            self._pace(start_s, index)
            finished_before = source.finished
            block = source.next_block(self._block_frames)
            self.output_log.append(OutputBlock(time.monotonic(), float(np.max(np.abs(block)))))
            blocks.append(block)
            self.started.set()
            index += 1
            if finished_before:
                if remaining_tail == 0:
                    break
                remaining_tail -= 1
        progress(Progress(1.0, "done"))
        played = np.concatenate(blocks)
        samples = np.repeat(played[:, None], len(request.input_channels), axis=1)
        return Recording(samples=samples, fs_hz=self._fs_hz, input_channels=request.input_channels)

    def monitor(
        self, channels: tuple[int, ...], on_block: BlockCallback, *, cancel: CancelToken
    ) -> None:
        start_s = time.monotonic()
        for index, block in enumerate(self._monitor_blocks):
            if cancel.is_cancelled:
                return
            self._pace(start_s, index)
            on_block(block)


# mypy checks that each fake conforms to its port.
_AUDIO: AudioIO = FakeAudioIO()
_CLOCK: Clock = FakeClock()
_REAL_CLOCK: Clock = RealClock()
_DSP: DspController = FakeDsp()
_MUTER: EmergencyMute = FakeMuter()
_MIC: MicArrayController = FakeMicArray()
_REPO: ProjectRepository = InMemoryProjectRepository()
