"""The Scarlett software loop on a fake room stream: probe, ring-out and its safety paths."""

import json
import math
import sys
import types
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from bench import scarlett_loop
from bench.__main__ import EXIT_ESTOP, EXIT_OK, main
from bench.config import load_config
from bench.devices import EmergencyStoppedError, RecordingError
from bench.ringout_report import DETECTOR_EARLY_DB, GATE_FREQUENCY_OCTAVES, detector_late_db
from bench.safe_player import LatencyBudgetError, SafeBlockSource
from bench.scarlett_loop import LoopError, ScarlettLoop, measure_loop
from clarivo.application import SafetyGuard
from tests.bench_fixtures import EXAMPLE, ScriptedOperator
from tests.room_stream import (
    FS_HZ,
    ROUND_TRIP_SAMPLES,
    CallbackAbort,
    RoomStream,
    fake_sounddevice,
    room_ir,
)

SCARLETT = EXAMPLE.with_name("bench.scarlett.example.toml")
STEP_DB = 0.5
STARTED = datetime(2026, 12, 7, 20, 0)
# Scarlett columns (zero-based): M23 = input 1, L1 = input 2, loopback = input 3, Output 1.
M23, L1, LOOPBACK, OUTPUT = 0, 1, 2, 0


@pytest.fixture(autouse=True)
def room(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    module = fake_sounddevice()
    monkeypatch.setitem(sys.modules, "sounddevice", module)
    # Seed 7 with a 1 kHz resonance: for crosspoint delays 0, 5 and 12 ms the lowest phase
    # crossing is 4.6-5.5 dB under the next one, so the ring frequency is not up to the noise.
    RoomStream.irs = {
        L1: room_ir(direct_ms=3.0, gain=0.2, seed=7, resonance_hz=1_000.0),
        M23: room_ir(direct_ms=2.0, gain=0.3, seed=2),
    }
    RoomStream.loopback = LOOPBACK
    RoomStream.output = OUTPUT
    return module


def _config_file(tmp_path: Path, *, configs: str | None = None) -> Path:
    text = SCARLETT.read_text(encoding="utf-8")
    text = text.replace("duration_s = 5.0", "duration_s = 1.0").replace(
        "tail_s = 3.0", "tail_s = 1.0"
    )
    text = text.replace("n_repeats = 3", "n_repeats = 2")
    text = text.replace("start_offset_db = 10.0", "start_offset_db = 3.0")
    text = text.replace('output_dir = "~/ClarivoBench"', f'output_dir = "{tmp_path.as_posix()}"')
    if configs is not None:
        text = text[: text.index("[[ringout.config]]")] + configs
    path = tmp_path / "scarlett.toml"
    path.write_text(text, encoding="utf-8")
    return path


TWO_CONFIGS = """
[[ringout.config]]
name = "direct"
levels_db = [[0.0]]

[[ringout.config]]
name = "delay_5ms"
levels_db = [[0.0]]
delays_ms = [[5.0]]
"""


# The loopback path's gain is not in the loop: -6 dB and +12 dB loopbacks must not move the
# prediction (with H against the loopback they moved it by 6 and 12 dB).
@pytest.mark.parametrize("loopback_gain", [1.0, 0.5, 4.0])
def test_ring_out_on_the_room_rings_at_the_nyquist_prediction(
    tmp_path: Path, loopback_gain: float
) -> None:
    RoomStream.loopback_gain = loopback_gain
    # Probe, then per configuration: run, reset after the ring.
    operator = ScriptedOperator(answers=[True, True, True, True, True])
    code = main(
        ["ringout", "--config", str(_config_file(tmp_path, configs=TWO_CONFIGS)), "--scarlett"],
        operator=operator,
    )
    assert code == EXIT_OK
    (run_dir,) = [p for p in tmp_path.iterdir() if p.is_dir()]
    assert run_dir.name.endswith("-ringout-scarlett")
    rows = json.loads((run_dir / "ringout.json").read_text(encoding="utf-8"))
    assert [row["config"] for row in rows] == ["direct", "delay_5ms"]
    for row in rows:
        assert row["rang"], row
        # The same bracket as the simulated ring-out (bench.ringout_report): the detector trips
        # up to 0.9 dB early and two steps late.
        error_db = row["master_db"] - row["nyquist"]["master_db"]
        assert -DETECTOR_EARLY_DB <= error_db <= detector_late_db(STEP_DB), row
        octaves = math.log2(row["detection"]["frequency_hz"] / row["nyquist"]["frequency_hz"])
        assert abs(octaves) <= GATE_FREQUENCY_OCTAVES, row
    report = next(run_dir.glob("validation-*.md")).read_text(encoding="utf-8")
    assert "Scarlett" in report
    assert f"{ROUND_TRIP_SAMPLES / FS_HZ * 1e3:.2f} ms" in report
    assert len(list(run_dir.glob("Z1_run*.npz"))) == 2
    # The stream was closed, and silent from the last ring on.
    (stream,) = RoomStream.instances
    assert stream.closed
    np.testing.assert_array_equal(stream.outputs[-1], 0.0)


def test_probe_measures_the_round_trip_and_the_loop_h(tmp_path: Path) -> None:
    RoomStream.loopback_gain = 0.5
    guard = SafetyGuard()
    config = load_config(_config_file(tmp_path), guard=guard)
    with ScarlettLoop(config, guard=guard) as rig:
        measured = measure_loop(
            config,
            rig=rig,
            operator=ScriptedOperator(answers=[True]),
            guard=guard,
            out_dir=tmp_path,
            started=STARTED,
        )
    assert measured is not None
    # The loopback delay is the IR peak (sub-sample); the room's round trip is whole samples.
    assert measured.round_trip_s == pytest.approx(ROUND_TRIP_SAMPLES / FS_HZ, abs=0.1 / FS_HZ)
    f = measured.freqs_hz
    band = (f >= 200.0) & (f <= 6_000.0)
    # H_loop: from the played sweep to the lobe, round trip included; the loopback gain is not.
    n_fft = 2 * (f.size - 1)
    expected = np.fft.rfft(RoomStream.irs[L1], n=n_fft) * np.exp(
        -2j * np.pi * f * ROUND_TRIP_SAMPLES / FS_HZ
    )
    ratio = measured.h[band, 0, 0] / expected[band]
    # Noise at -60 dBFS against a sweep at -20 dBFS through a 0.2 gain, two runs averaged: the
    # in-band error stays within 0.5 dB except at deep notches, so the medians of the level and
    # phase errors are checked tightly. A wrong round trip of one sample would turn the phase by
    # 0.13 rad at 1 kHz.
    assert abs(float(np.median(20 * np.log10(np.abs(ratio))))) < 0.1
    assert abs(float(np.median(np.angle(ratio)))) < 0.01


def test_declining_the_probe_plays_nothing(tmp_path: Path) -> None:
    operator = ScriptedOperator(answers=[False])
    code = main(
        ["ringout", "--config", str(_config_file(tmp_path)), "--scarlett"], operator=operator
    )
    assert code != EXIT_OK
    (stream,) = RoomStream.instances
    assert all(not np.any(block) for block in stream.outputs)


def test_estop_during_the_ring_out_silences_and_exits(tmp_path: Path) -> None:
    operator = ScriptedOperator(answers=[True, True], estop_after_polls=1_000)
    code = main(
        ["ringout", "--config", str(_config_file(tmp_path, configs=TWO_CONFIGS)), "--scarlett"],
        operator=operator,
    )
    assert code == EXIT_ESTOP
    assert any("phần mềm" in line for line in operator.lines)
    (stream,) = RoomStream.instances
    assert stream.closed
    np.testing.assert_array_equal(stream.outputs[-1], 0.0)


class _EstopInSecondRingout(ScriptedOperator):
    """Presses the E-STOP 50 polls into the second ring-out (after its fourth question)."""

    def poll_estop(self) -> bool:
        if len(self.questions) < 4:
            return False
        self._polls += 1
        return self._polls == 50


def test_ring_outs_done_before_an_estop_are_saved_and_reported(tmp_path: Path) -> None:
    operator = _EstopInSecondRingout(answers=[True, True, True, True])
    code = main(
        ["ringout", "--config", str(_config_file(tmp_path, configs=TWO_CONFIGS)), "--scarlett"],
        operator=operator,
    )
    assert code == EXIT_ESTOP
    (run_dir,) = [p for p in tmp_path.iterdir() if p.is_dir()]
    rows = json.loads((run_dir / "ringout.json").read_text(encoding="utf-8"))
    assert [row["config"] for row in rows] == ["direct"]
    report = next(run_dir.glob("validation-*.md")).read_text(encoding="utf-8")
    assert "Dừng giữa chừng" in report


def test_the_master_limit_keeps_the_detector_ceiling_first(tmp_path: Path) -> None:
    # Output ceiling -12 dBFS, detector ceiling -20 dBFS, 1 dB margin: +7 dB, under the +12 dB
    # of the configuration.
    assert scarlett_loop.scarlett_max_master_db(SafetyGuard(), n_lobes=1) == pytest.approx(7.0)
    # Two coherent lobes add 6.02 dB at the output.
    assert scarlett_loop.scarlett_max_master_db(SafetyGuard(), n_lobes=2) == pytest.approx(
        7.0 - 20 * math.log10(2)
    )
    operator = ScriptedOperator(answers=[True, False])
    main(
        ["ringout", "--config", str(_config_file(tmp_path, configs=TWO_CONFIGS)), "--scarlett"],
        operator=operator,
    )
    assert "giới hạn tuyệt đối +7.0 dB" in operator.questions[1]


def test_a_crosspoint_above_0_db_is_refused(tmp_path: Path) -> None:
    guard = SafetyGuard()
    config = load_config(_config_file(tmp_path), guard=guard)
    with ScarlettLoop(config, guard=guard) as rig, pytest.raises(LoopError, match="<= 0 dB"):
        rig.apply_crosspoints({("Z1", "L1"): (1.0, 0.0)})


def test_scarlett_and_simulate_together_are_refused(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        main(
            ["ringout", "--config", str(_config_file(tmp_path)), "--scarlett", "--simulate"],
            operator=ScriptedOperator(answers=[]),
        )


def test_two_zones_are_refused(tmp_path: Path) -> None:
    path = _config_file(tmp_path)
    text = path.read_text(encoding="utf-8").replace('names = ["Z1"]', 'names = ["Z1", "Z2"]')
    text = text.replace("levels_db = [[0.0]]", "levels_db = [[0.0], [0.0]]")
    text = text.replace("delays_ms = [[5.0]]", "delays_ms = [[5.0], [5.0]]").replace(
        "delays_ms = [[12.0]]", "delays_ms = [[12.0], [12.0]]"
    )
    path.write_text(text, encoding="utf-8")
    guard = SafetyGuard()
    with pytest.raises(LoopError, match="one zone"):
        ScarlettLoop(load_config(path, guard=guard), guard=guard)


def test_a_delay_that_is_not_a_whole_sample_is_refused(tmp_path: Path) -> None:
    guard = SafetyGuard()
    config = load_config(_config_file(tmp_path), guard=guard)
    with ScarlettLoop(config, guard=guard) as rig, pytest.raises(LoopError, match="whole"):
        rig.apply_crosspoints({("Z1", "L1"): (0.0, 0.01)})


def test_an_unknown_crosspoint_is_refused(tmp_path: Path) -> None:
    guard = SafetyGuard()
    config = load_config(_config_file(tmp_path), guard=guard)
    with ScarlettLoop(config, guard=guard) as rig, pytest.raises(LoopError, match="unknown"):
        rig.apply_crosspoints({("Z1", "L9"): (0.0, 0.0)})


def test_a_slow_device_is_refused_before_it_starts(tmp_path: Path) -> None:
    RoomStream.output_latency_s = 0.040
    guard = SafetyGuard()
    config = load_config(_config_file(tmp_path), guard=guard)
    with pytest.raises(LatencyBudgetError):
        ScarlettLoop(config, guard=guard).__enter__()
    (stream,) = RoomStream.instances
    assert stream.closed
    assert not stream.started


def test_a_stalled_stream_trips_and_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scarlett_loop, "STALL_TIMEOUT_S", 0.05)
    RoomStream.stall = True
    guard = SafetyGuard()
    config = load_config(_config_file(tmp_path), guard=guard)
    with ScarlettLoop(config, guard=guard) as rig:
        rig.apply_crosspoints({("Z1", "L1"): (0.0, 0.0)})
        with pytest.raises(LoopError, match="stopped delivering"):
            rig.record(512)
    assert guard.trip_reason == "audio stream stalled"


def _count_probes(monkeypatch: pytest.MonkeyPatch) -> list[SafeBlockSource]:
    """The source of each probe, appended once it has started (``start_probe`` returned).

    The tests schedule device events from these flags, not from a block count: the idle stream is
    not paced, so a fixed block can come and go before a probe starts on a slow machine.
    """
    started: list[SafeBlockSource] = []
    start_probe = scarlett_loop.LoopProcessor.start_probe

    def start_and_flag(self: scarlett_loop.LoopProcessor, source: SafeBlockSource) -> None:
        start_probe(self, source)
        started.append(source)

    monkeypatch.setattr(scarlett_loop.LoopProcessor, "start_probe", start_and_flag)
    return started


def _overflow_once_probing(probes: list[SafeBlockSource]) -> Iterator[str]:
    """No problem until the first probe has started, then one overflow."""
    while not probes:
        yield ""
    yield "input overflow"


def test_a_device_problem_during_the_probe_is_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    RoomStream.status = _overflow_once_probing(_count_probes(monkeypatch))
    guard = SafetyGuard()
    config = load_config(_config_file(tmp_path), guard=guard)
    with ScarlettLoop(config, guard=guard) as rig, pytest.raises(RecordingError, match="overflow"):
        measure_loop(
            config,
            rig=rig,
            operator=ScriptedOperator(answers=[True]),
            guard=guard,
            out_dir=tmp_path,
            started=STARTED,
        )


def _measure(tmp_path: Path, operator: ScriptedOperator) -> SafetyGuard:
    guard = SafetyGuard()
    config = load_config(_config_file(tmp_path), guard=guard)
    with ScarlettLoop(config, guard=guard) as rig:
        measure_loop(
            config, rig=rig, operator=operator, guard=guard, out_dir=tmp_path, started=STARTED
        )
    return guard


def test_estop_during_the_probe_stops_it(tmp_path: Path) -> None:
    with pytest.raises(EmergencyStoppedError):
        _measure(tmp_path, ScriptedOperator(answers=[True], estop_after_polls=3))
    (stream,) = RoomStream.instances
    np.testing.assert_array_equal(stream.outputs[-1], 0.0)


def test_a_round_trip_change_between_runs_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The round trip grows by 10 samples as the second run starts.
    probes = _count_probes(monkeypatch)
    RoomStream.slip_when = lambda: len(probes) >= 2
    RoomStream.slip_samples = 10
    with pytest.raises(LoopError, match="round trip changed"):
        _measure(tmp_path, ScriptedOperator(answers=[True]))


def test_an_error_in_the_callback_aborts_the_stream_and_is_raised(tmp_path: Path) -> None:
    RoomStream.bad_input = True
    with pytest.raises(RecordingError, match="callback"):
        _measure(tmp_path, ScriptedOperator(answers=[True]))
    (stream,) = RoomStream.instances
    assert isinstance(stream.error, CallbackAbort)
    np.testing.assert_array_equal(stream.outputs[-1], 0.0)


def test_a_silent_lobe_is_refused(tmp_path: Path) -> None:
    # L1 unplugged: its input carries room noise only (a zero FIR), like an open preamp.
    RoomStream.irs = {M23: room_ir(direct_ms=2.0, gain=0.3, seed=2), L1: np.zeros(2)}
    guard = SafetyGuard()
    config = load_config(_config_file(tmp_path), guard=guard)
    with ScarlettLoop(config, guard=guard) as rig, pytest.raises(LoopError, match="no signal"):
        measure_loop(
            config,
            rig=rig,
            operator=ScriptedOperator(answers=[True]),
            guard=guard,
            out_dir=tmp_path,
            started=STARTED,
        )
