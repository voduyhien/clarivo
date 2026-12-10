"""Guarded playback: every stimulus block passes the E-STOP check (task 2.3, ADR-0016)."""

import math
import random
import threading
import time

import numpy as np
import pytest

from clarivo.application import SafetyGuard
from clarivo.application.errors import (
    EmergencyStopActiveError,
    InvalidStimulusError,
    LatencyBudgetError,
    LevelAboveCeilingError,
)
from clarivo.application.guarded_audio import (
    ESTOP_AUDIO_BUDGET_S,
    GuardedStimulus,
    check_latency_budget,
    play_guarded,
)
from clarivo.application.safety import (
    DEFAULT_OUTPUT_CEILINGS,
    SILENCE_FLOOR_DBFS,
    OutputPath,
)
from clarivo.ports.audio import PlayRecordRequest
from clarivo.ports.cancellation import CancelToken, no_progress
from clarivo.ports.errors import DeviceConnectionError
from port_fakes import FakeAudioIO

FS_HZ = 48_000.0
ZONE = OutputPath.ZONE_STIMULUS
ZONE_CEILING = DEFAULT_OUTPUT_CEILINGS.ceiling_dbfs(ZONE)


def _tone(duration_s: float = 0.1) -> np.ndarray:
    t = np.arange(round(duration_s * FS_HZ)) / FS_HZ
    return np.sin(2.0 * np.pi * 1_000.0 * t)


def _request(tail_s: float = 0.0) -> PlayRecordRequest:
    return PlayRecordRequest(output_channel=0, input_channels=(0, 1), fs_hz=FS_HZ, tail_s=tail_s)


class TestGuardedStimulus:
    def test_peak_is_scaled_to_the_authorised_level(self) -> None:
        source = GuardedStimulus(_tone(), guard=SafetyGuard(), path=ZONE, level_dbfs=-20.0)
        block = source.next_block(4_800)
        assert 20.0 * math.log10(float(np.max(np.abs(block)))) == pytest.approx(-20.0, abs=1e-9)

    def test_level_above_the_ceiling_is_refused_before_any_block(self) -> None:
        with pytest.raises(LevelAboveCeilingError):
            GuardedStimulus(_tone(), guard=SafetyGuard(), path=ZONE, level_dbfs=ZONE_CEILING + 1)

    def test_tripped_guard_refuses_a_new_source(self) -> None:
        guard = SafetyGuard()
        guard.trip("operator")
        with pytest.raises(EmergencyStopActiveError):
            GuardedStimulus(_tone(), guard=guard, path=ZONE, level_dbfs=-20.0)

    @pytest.mark.parametrize(
        "stimulus", [np.zeros(100), np.zeros((10, 2)), np.array([0.1, np.nan]), np.array([])]
    )
    def test_invalid_stimulus_is_refused(self, stimulus: np.ndarray) -> None:
        with pytest.raises(InvalidStimulusError):
            GuardedStimulus(stimulus, guard=SafetyGuard(), path=ZONE, level_dbfs=-20.0)

    def test_trip_silences_the_next_block_and_every_block_after(self) -> None:
        guard = SafetyGuard()
        source = GuardedStimulus(_tone(), guard=guard, path=ZONE, level_dbfs=-20.0)
        assert np.any(source.next_block(256))
        guard.trip("operator")
        assert not np.any(source.next_block(256))
        assert source.stopped and source.finished
        guard.reset()
        # Never resumes by itself after a reset.
        assert not np.any(source.next_block(256))

    def test_end_is_padded_with_silence(self) -> None:
        source = GuardedStimulus(np.ones(300), guard=SafetyGuard(), path=ZONE, level_dbfs=-20.0)
        first = source.next_block(256)
        finished_after_first = source.finished
        second = source.next_block(256)
        assert not finished_after_first and source.finished
        assert np.count_nonzero(first) == 256 and np.count_nonzero(second) == 44

    def test_an_error_while_producing_a_block_trips_the_guard(self) -> None:
        guard = SafetyGuard()
        source = GuardedStimulus(_tone(), guard=guard, path=ZONE, level_dbfs=-20.0)
        with pytest.raises(InvalidStimulusError):
            source.next_block(-1)
        assert guard.is_tripped() and source.stopped


class TestLatencyBudget:
    def test_budget_is_adr_0016(self) -> None:
        assert ESTOP_AUDIO_BUDGET_S == 0.050

    def test_small_block_and_latency_pass(self) -> None:
        check_latency_budget(block_frames=256, fs_hz=FS_HZ, output_latency_s=0.010)

    def test_over_budget_is_refused(self) -> None:
        # 2048 frames = 42.7 ms, plus 10 ms output latency.
        with pytest.raises(LatencyBudgetError, match="50"):
            check_latency_budget(block_frames=2_048, fs_hz=FS_HZ, output_latency_s=0.010)

    def test_extra_latency_counts(self) -> None:
        with pytest.raises(LatencyBudgetError):
            check_latency_budget(
                block_frames=256, fs_hz=FS_HZ, output_latency_s=0.010, extra_latency_s=0.040
            )

    @pytest.mark.parametrize(("frames", "latency_s"), [(0, 0.0), (256, -0.001), (256, math.nan)])
    def test_invalid_values_are_refused(self, frames: int, latency_s: float) -> None:
        with pytest.raises(LatencyBudgetError):
            check_latency_budget(block_frames=frames, fs_hz=FS_HZ, output_latency_s=latency_s)


class TestPlayGuarded:
    def test_records_the_stimulus_at_its_level(self) -> None:
        audio = FakeAudioIO(fs_hz=FS_HZ)
        recording = play_guarded(
            audio,
            SafetyGuard(),
            stimulus=_tone(),
            path=ZONE,
            level_dbfs=-20.0,
            request=_request(tail_s=0.01),
            cancel=CancelToken(),
            progress=no_progress,
            extra_latency_s=0.0,
        )
        assert recording.samples.shape[1] == 2
        assert 20.0 * math.log10(float(np.max(np.abs(recording.samples)))) == pytest.approx(-20.0)
        assert recording.duration_s >= 0.11

    def test_the_applied_level_is_tracked_while_playing(self) -> None:
        guard = SafetyGuard()
        seen: list[float] = []

        class Spy(FakeAudioIO):
            def play_and_record(self, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
                seen.append(guard.applied_dbfs(ZONE))
                return super().play_and_record(*args, **kwargs)  # type: ignore[arg-type]

        play_guarded(
            Spy(fs_hz=FS_HZ),
            guard,
            stimulus=_tone(),
            path=ZONE,
            level_dbfs=-20.0,
            request=_request(),
            cancel=CancelToken(),
            progress=no_progress,
            extra_latency_s=0.0,
        )
        assert seen == [-20.0]
        assert guard.applied_dbfs(ZONE) == SILENCE_FLOOR_DBFS

    def test_a_sample_rate_mismatch_is_refused(self) -> None:
        with pytest.raises(InvalidStimulusError, match="sample rate"):
            play_guarded(
                FakeAudioIO(fs_hz=44_100.0),
                SafetyGuard(),
                stimulus=_tone(),
                path=ZONE,
                level_dbfs=-20.0,
                request=_request(),
                cancel=CancelToken(),
                progress=no_progress,
                extra_latency_s=0.0,
            )

    def test_a_device_over_the_budget_plays_nothing(self) -> None:
        audio = FakeAudioIO(fs_hz=FS_HZ, block_frames=4_096)
        with pytest.raises(LatencyBudgetError):
            play_guarded(
                audio,
                SafetyGuard(),
                stimulus=_tone(),
                path=ZONE,
                level_dbfs=-20.0,
                request=_request(),
                cancel=CancelToken(),
                progress=no_progress,
                extra_latency_s=0.0,
            )
        assert audio.output_log == []

    def test_a_lost_device_trips_the_guard(self) -> None:
        guard = SafetyGuard()
        with pytest.raises(DeviceConnectionError):
            play_guarded(
                FakeAudioIO(fs_hz=FS_HZ, fail_after_blocks=3),
                guard,
                stimulus=_tone(),
                path=ZONE,
                level_dbfs=-20.0,
                request=_request(),
                cancel=CancelToken(),
                progress=no_progress,
                extra_latency_s=0.0,
            )
        assert guard.is_tripped()
        assert guard.applied_dbfs(ZONE) == SILENCE_FLOOR_DBFS

    def test_any_other_error_still_returns_the_level_to_silence(self) -> None:
        guard = SafetyGuard()

        class Broken(FakeAudioIO):
            def play_and_record(self, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
                msg = "adapter bug"
                raise RuntimeError(msg)

        with pytest.raises(RuntimeError, match="adapter bug"):
            play_guarded(
                Broken(fs_hz=FS_HZ),
                guard,
                stimulus=_tone(),
                path=ZONE,
                level_dbfs=-20.0,
                request=_request(),
                cancel=CancelToken(),
                progress=no_progress,
                extra_latency_s=0.0,
            )
        assert guard.applied_dbfs(ZONE) == SILENCE_FLOOR_DBFS
        # Only a lost device trips here; other errors are left to SafeMeasurementSession.
        assert not guard.is_tripped()

    def test_a_trip_during_playback_is_reported(self) -> None:
        guard = SafetyGuard()
        timer = threading.Timer(0.05, guard.trip, args=("operator",))
        timer.start()
        with pytest.raises(EmergencyStopActiveError, match="operator"):
            play_guarded(
                FakeAudioIO(fs_hz=FS_HZ, realtime=True),
                guard,
                stimulus=_tone(0.3),
                path=ZONE,
                level_dbfs=-20.0,
                request=_request(),
                cancel=CancelToken(),
                progress=no_progress,
                extra_latency_s=0.0,
            )
        timer.join()


def test_stimulus_is_silent_within_50_ms_of_a_trip() -> None:
    """ADR-0016: from the trip to silence at the output, at most 50 ms.

    The trip comes from another thread at a random moment after playback has started (the
    fake signals its first block), well before the 1 s stimulus ends. What this proves: no loud
    block is handed out after the trip, so the output is silent at most one block plus the
    output latency later (256 frames at 48 kHz = 5.3 ms, plus 5 ms). Measured over 100 runs
    (task 2.3): 5.1-10.3 ms. The budget itself is the assertion, never widened.
    """
    rng = random.Random(1)
    worst_s = 0.0
    for _ in range(30):
        guard = SafetyGuard()
        audio = FakeAudioIO(fs_hz=FS_HZ, realtime=True)
        errors: list[BaseException] = []

        def play(
            audio: FakeAudioIO = audio,
            guard: SafetyGuard = guard,
            errors: list[BaseException] = errors,
        ) -> None:
            try:
                play_guarded(
                    audio,
                    guard,
                    stimulus=_tone(1.0),
                    path=ZONE,
                    level_dbfs=-20.0,
                    request=_request(),
                    cancel=CancelToken(),
                    progress=no_progress,
                    extra_latency_s=0.0,
                )
            except EmergencyStopActiveError as error:
                errors.append(error)

        player = threading.Thread(target=play)
        player.start()
        assert audio.started.wait(5.0)
        time.sleep(rng.uniform(0.0, 0.03))
        tripped_at = time.monotonic()
        guard.trip("timing test")
        player.join()
        assert len(errors) == 1, "the trip must interrupt the playback"
        loud = [b for b in audio.output_log if b.peak > 0.0]
        assert loud, "playback had started"
        block_s = audio.block_frames / audio.fs_hz
        silent_at = loud[-1].handed_at_s + block_s + audio.output_latency_s
        worst_s = max(worst_s, silent_at - tripped_at)
    assert worst_s <= ESTOP_AUDIO_BUDGET_S, f"worst silence time {worst_s * 1e3:.1f} ms"
