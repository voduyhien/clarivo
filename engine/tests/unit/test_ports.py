"""Value objects and helpers of ``clarivo.ports`` (task 2.3, ADR-0016)."""

import math
import threading
from uuid import uuid4

import numpy as np
import pytest

from clarivo.domain.geometry import Point3D
from clarivo.domain.room import Project, ProjectId
from clarivo.domain.units import Length
from clarivo.ports.audio import PlayRecordRequest, Recording
from clarivo.ports.cancellation import CancelToken, Progress
from clarivo.ports.dsp_controller import (
    BandFilter,
    ChannelMismatch,
    CrosspointSetting,
    DspSnapshot,
    EqPoint,
    EqRole,
    LevelPoint,
    LevelRole,
    MeasurementRoute,
    PeqBand,
    RouteTarget,
    TemplateReport,
)
from clarivo.ports.errors import (
    InvalidPortValueError,
    OperationCancelledError,
    ProjectNotFoundError,
)
from clarivo.ports.mic_array import LobeReading
from port_fakes import InMemoryProjectRepository, RealClock


class TestCancelToken:
    def test_starts_not_cancelled(self) -> None:
        token = CancelToken()
        assert not token.is_cancelled
        token.raise_if_cancelled()

    def test_cancel_from_another_thread_is_seen(self) -> None:
        token = CancelToken()
        worker = threading.Thread(target=token.cancel, args=("operator",))
        worker.start()
        worker.join()
        assert token.is_cancelled
        assert token.reason == "operator"
        with pytest.raises(OperationCancelledError, match="operator"):
            token.raise_if_cancelled()

    def test_first_reason_is_kept(self) -> None:
        token = CancelToken()
        token.cancel("first")
        token.cancel("second")
        assert token.reason == "first"

    def test_wait_returns_when_cancelled(self) -> None:
        token = CancelToken()
        assert not token.wait(0.0)
        token.cancel("stop")
        assert token.wait(10.0)


class TestProgress:
    @pytest.mark.parametrize("fraction", [0.0, 0.5, 1.0])
    def test_fraction_in_range(self, fraction: float) -> None:
        assert Progress(fraction, "sweep").fraction == fraction

    @pytest.mark.parametrize("fraction", [-0.1, 1.1, math.nan])
    def test_fraction_out_of_range_is_refused(self, fraction: float) -> None:
        with pytest.raises(InvalidPortValueError, match="fraction"):
            Progress(fraction, "sweep")


class TestPlayRecordRequest:
    def test_valid(self) -> None:
        request = PlayRecordRequest(
            output_channel=0, input_channels=(1, 2), fs_hz=48_000.0, tail_s=1.5
        )
        assert request.input_channels == (1, 2)

    @pytest.mark.parametrize(
        ("kwargs", "match"),
        [
            ({"output_channel": -1}, "output_channel"),
            ({"input_channels": ()}, "input"),
            ({"input_channels": (1, 1)}, "twice"),
            ({"input_channels": (-2,)}, "input"),
            ({"fs_hz": 0.0}, "fs_hz"),
            ({"fs_hz": math.inf}, "fs_hz"),
            ({"tail_s": -1.0}, "tail_s"),
            ({"tail_s": math.nan}, "tail_s"),
        ],
    )
    def test_invalid_values_are_refused(self, kwargs: dict[str, object], match: str) -> None:
        base: dict[str, object] = {
            "output_channel": 0,
            "input_channels": (1,),
            "fs_hz": 48_000.0,
            "tail_s": 0.0,
        }
        with pytest.raises(InvalidPortValueError, match=match):
            PlayRecordRequest(**{**base, **kwargs})  # type: ignore[arg-type]


class TestRecording:
    def test_samples_are_a_read_only_copy(self) -> None:
        data = np.zeros((10, 2))
        recording = Recording(samples=data, fs_hz=48_000.0, input_channels=(3, 4))
        data[0, 0] = 1.0
        assert recording.samples[0, 0] == 0.0
        with pytest.raises(ValueError, match="read-only"):
            recording.samples[0, 0] = 1.0

    def test_channel_count_must_match(self) -> None:
        with pytest.raises(InvalidPortValueError, match="channels"):
            Recording(samples=np.zeros((10, 2)), fs_hz=48_000.0, input_channels=(1,))

    @pytest.mark.parametrize("bad", [np.zeros(10), np.full((4, 1), np.nan)])
    def test_samples_must_be_finite_2d(self, bad: np.ndarray) -> None:
        with pytest.raises(InvalidPortValueError, match="samples"):
            Recording(samples=bad, fs_hz=48_000.0, input_channels=(1,))

    def test_duration(self) -> None:
        recording = Recording(samples=np.zeros((480, 1)), fs_hz=48_000.0, input_channels=(0,))
        assert recording.duration_s == pytest.approx(0.01)


class TestLevelPoint:
    @pytest.mark.parametrize("role", [LevelRole.ZONE_LEVEL, LevelRole.SPEAKER_LEVEL])
    def test_numbered_roles_need_an_index(self, role: LevelRole) -> None:
        assert LevelPoint(role, 2).index == 2
        with pytest.raises(InvalidPortValueError, match="index"):
            LevelPoint(role)
        with pytest.raises(InvalidPortValueError, match="index"):
            LevelPoint(role, 0)

    def test_single_blocks_take_no_index(self) -> None:
        assert LevelPoint(LevelRole.MASTER).index is None
        with pytest.raises(InvalidPortValueError, match="index"):
            LevelPoint(LevelRole.MASTER, 1)


class TestCrosspointSetting:
    def test_valid(self) -> None:
        setting = CrosspointSetting(
            tesira_input=1, zone_output=2, level_db=-12.0, delay_ms=15.0, enabled=True
        )
        assert setting.delay_ms == 15.0

    @pytest.mark.parametrize(
        ("kwargs", "match"),
        [
            ({"tesira_input": 0}, "tesira_input"),
            ({"zone_output": 0}, "zone_output"),
            ({"level_db": math.nan}, "level_db"),
            ({"delay_ms": -1.0}, "delay_ms"),
            ({"delay_ms": math.inf}, "delay_ms"),
        ],
    )
    def test_invalid_values_are_refused(self, kwargs: dict[str, object], match: str) -> None:
        base: dict[str, object] = {
            "tesira_input": 1,
            "zone_output": 1,
            "level_db": 0.0,
            "delay_ms": 0.0,
            "enabled": True,
        }
        with pytest.raises(InvalidPortValueError, match=match):
            CrosspointSetting(**{**base, **kwargs})  # type: ignore[arg-type]


class TestPeqBand:
    @pytest.mark.parametrize(
        ("kwargs", "match"),
        [
            ({"channel": 0}, "channel"),
            ({"band": 0}, "band"),
            ({"frequency_hz": 0.0}, "frequency_hz"),
            ({"gain_db": math.inf}, "gain_db"),
            ({"q": 0.0}, "q"),
        ],
    )
    def test_invalid_values_are_refused(self, kwargs: dict[str, object], match: str) -> None:
        base: dict[str, object] = {
            "channel": 1,
            "band": 1,
            "frequency_hz": 1_000.0,
            "gain_db": -3.0,
            "q": 4.0,
            "bypassed": False,
        }
        with pytest.raises(InvalidPortValueError, match=match):
            PeqBand(**{**base, **kwargs})  # type: ignore[arg-type]


class TestBandFilter:
    def test_valid(self) -> None:
        assert BandFilter(highpass_hz=100.0, lowpass_hz=8_000.0).lowpass_hz == 8_000.0

    @pytest.mark.parametrize(
        ("highpass_hz", "lowpass_hz"), [(0.0, 8_000.0), (8_000.0, 100.0), (100.0, math.nan)]
    )
    def test_invalid_edges_are_refused(self, highpass_hz: float, lowpass_hz: float) -> None:
        with pytest.raises(InvalidPortValueError, match="pass"):
            BandFilter(highpass_hz=highpass_hz, lowpass_hz=lowpass_hz)


class TestMeasurementRoute:
    def test_zone_and_output_need_an_index(self) -> None:
        assert MeasurementRoute(RouteTarget.ZONE, 3).index == 3
        with pytest.raises(InvalidPortValueError, match="index"):
            MeasurementRoute(RouteTarget.OUTPUT)

    @pytest.mark.parametrize("target", [RouteTarget.NONE, RouteTarget.TALKER_SIMULATOR])
    def test_others_take_no_index(self, target: RouteTarget) -> None:
        with pytest.raises(InvalidPortValueError, match="index"):
            MeasurementRoute(target, 1)


class TestEqPoint:
    @pytest.mark.parametrize("role", list(EqRole))
    def test_index_is_one_based(self, role: EqRole) -> None:
        assert EqPoint(role, 3).index == 3
        with pytest.raises(InvalidPortValueError, match="index"):
            EqPoint(role, 0)


class TestDspSnapshot:
    def test_id_must_not_be_empty(self) -> None:
        assert DspSnapshot("before-H").snapshot_id == "before-H"
        with pytest.raises(InvalidPortValueError, match="snapshot_id"):
            DspSnapshot("")


class TestTemplateReport:
    def test_ok_only_when_nothing_is_wrong(self) -> None:
        assert TemplateReport().ok
        assert not TemplateReport(missing_tags=("CL_MeasMute",)).ok
        mismatch = ChannelMismatch(tag="CL_InGain", expected=12, found=8)
        assert not TemplateReport(channel_mismatches=(mismatch,)).ok


class TestLobeReading:
    def test_channel_is_one_based(self) -> None:
        aim = Point3D(Length(1.0), Length(2.0), Length(1.2))
        assert LobeReading(channel=1, aim=aim).channel == 1
        with pytest.raises(InvalidPortValueError, match="channel"):
            LobeReading(channel=0, aim=aim)


class TestFakes:
    """The fakes used by the application tests behave like their ports promise."""

    def test_repository_raises_its_own_error(self) -> None:
        repo = InMemoryProjectRepository()
        project = Project(id=ProjectId(uuid4()), name="P", client="C", site="S", engineer="E")
        repo.save(project)
        assert repo.load(project.id) is project
        assert repo.list_projects() == (project,)
        with pytest.raises(ProjectNotFoundError):
            repo.load(ProjectId(uuid4()))

    def test_real_clock_sleep_is_cancellable(self) -> None:
        token = CancelToken()
        token.cancel("stop")
        with pytest.raises(OperationCancelledError):
            RealClock().sleep_s(10.0, token)
