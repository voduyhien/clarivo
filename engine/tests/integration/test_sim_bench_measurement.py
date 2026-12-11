"""Measure the four paths through the whole bench simulator and get the virtual room back.

A sweep goes through the SafetyGuard, SimAudioIO and SimDsp (route, mutes), into the virtual
room; the two-channel transfer function against the loopback recovers S, H, D and M. This tests
the measurement chain, not the room model (task 2.4 PR 3b).
"""

import dataclasses
import functools
import uuid

import numpy as np
import pytest
import scipy.signal
from numpy.typing import NDArray

from clarivo.adapters.sim.sim_audio import NoiseFloor
from clarivo.adapters.sim.virtual_room import (
    OctaveAbsorption,
    SurfaceAbsorption,
    VirtualRoomConfig,
)
from clarivo.application.guarded_audio import play_guarded
from clarivo.application.safety import OutputPath, SafetyGuard
from clarivo.bootstrap import SimulatedBench, build_simulated_bench
from clarivo.domain.geometry import Angle
from clarivo.domain.people import TalkerPosition, TalkerPositionId
from clarivo.domain.room import Room
from clarivo.dsp.bands import third_octave_bands
from clarivo.dsp.sweep import ExponentialSweep, generate_sweep
from clarivo.dsp.transfer import Regularisation, transfer_function
from clarivo.ports.audio import DvsLayout, PlayRecordRequest
from clarivo.ports.cancellation import CancelToken, no_progress
from clarivo.ports.dsp_controller import LevelPoint, LevelRole, MeasurementRoute, RouteTarget
from room_fixtures import p, valid_room

FS_HZ = 48_000.0
IR_S = 0.3
SWEEP = ExponentialSweep(f_start_hz=50.0, f_end_hz=16_000.0, duration_s=2.0, fs_hz=FS_HZ)
CHECK_BAND_HZ = (100.0, 8_000.0)
# Bench latency after the PC for the E-STOP budget: Dante receive + Tesira, a Phase 1 figure.
EXTRA_LATENCY_S = 0.005
# A sweep at -20 dBFS against -70 dBFS noise and 2 s of sweep gain: well over 60 dB SNR in every
# third octave of the check band, so the measured band levels sit within a few hundredths of a
# dB of the truth; 0.5 dB leaves room only for the regularisation at the band edges.
TOLERANCE_DB = 0.5
MIN_IR_CORRELATION = 0.999


@functools.cache
def _room() -> Room:
    talker = TalkerPosition(
        TalkerPositionId(uuid.UUID(int=11)), p(2.0, 1.5), Angle.from_deg(90), name="T1"
    )
    return dataclasses.replace(valid_room(), talker_positions=(talker,))


@functools.cache
def _bench() -> SimulatedBench:
    config = VirtualRoomConfig(
        fs_hz=FS_HZ,
        absorption=SurfaceAbsorption.uniform(OctaveAbsorption.uniform(0.3)),
        ir_length_s=IR_S,
        seed=4,
    )
    return build_simulated_bench(
        _room(), config, common_latency_ms=5.0, noise=NoiseFloor(-70.0, seed=2)
    )


def _measure(
    bench: SimulatedBench, route: MeasurementRoute, path: OutputPath, inputs: tuple[int, ...]
) -> tuple[NDArray[np.float64], NDArray[np.complex128]]:
    layout = DvsLayout.default_for(_room())
    bench.dsp.route_measurement(route)
    channel = bench.dsp.measurement_mute_layout.channel_for(route)
    bench.dsp.set_mute(LevelPoint(LevelRole.MEASUREMENT_MASTER), 1, muted=False)
    bench.dsp.set_mute(LevelPoint(LevelRole.MEASUREMENT_MUTE), channel, muted=False)
    request = PlayRecordRequest(0, (layout.loopback_input, *inputs), FS_HZ, tail_s=IR_S)
    recording = play_guarded(
        bench.audio,
        SafetyGuard(),
        stimulus=generate_sweep(SWEEP),
        path=path,
        level_dbfs=-20.0,
        request=request,
        cancel=CancelToken(),
        progress=no_progress,
        extra_latency_s=EXTRA_LATENCY_S,
    )
    bench.dsp.restore_safe_state()
    samples = np.asarray(recording.samples)
    tf = transfer_function(
        samples[:, 1:], samples[:, 0], FS_HZ, Regularisation(band_hz=(50.0, 16_000.0))
    )
    return tf.freqs_hz, tf.values


def _band_levels_db(freqs_hz: NDArray[np.float64], values: NDArray[np.complex128]) -> list[float]:
    levels = []
    for band in third_octave_bands(*CHECK_BAND_HZ):
        rows = (freqs_hz >= band.lower_hz) & (freqs_hz < band.upper_hz)
        levels.append(10 * np.log10(np.mean(np.abs(values[rows]) ** 2)))
    return levels


def _truth(ir: NDArray[np.float64], n_fft: int) -> NDArray[np.complex128]:
    return np.fft.rfft(ir, n=n_fft)


def _assert_matches(
    freqs_hz: NDArray[np.float64], measured: NDArray[np.complex128], ir: NDArray[np.float64]
) -> None:
    n_fft = 2 * (freqs_hz.size - 1)
    got = _band_levels_db(freqs_hz, measured)
    expected = _band_levels_db(freqs_hz, _truth(ir, n_fft))
    assert np.max(np.abs(np.subtract(got, expected))) < TOLERANCE_DB
    # Band levels cannot see polarity or delay: the measured IR must also line up with the
    # truth sample for sample, both seen through the same check-band filter (the sweep does
    # not reach the truth's energy outside it).
    band = scipy.signal.butter(4, CHECK_BAND_HZ, btype="bandpass", fs=FS_HZ, output="sos")
    measured_ir = scipy.signal.sosfilt(band, np.fft.irfft(measured, n=n_fft))[: ir.size]
    ir = scipy.signal.sosfilt(band, ir)
    correlation = float(np.dot(measured_ir, ir) / np.linalg.norm(measured_ir) / np.linalg.norm(ir))
    assert correlation > MIN_IR_CORRELATION


@pytest.mark.slow
def test_zone_route_measures_s_and_h() -> None:
    bench = _bench()
    layout = DvsLayout.default_for(_room())
    lobe_inputs = tuple(layout.lobe_inputs[lobe.id] for _, lobe in _room().lobes)
    for k in range(len(_room().zones)):
        bench.audio.place_measurement_mic_at_seat(_room().seats[0].id)
        freqs, values = _measure(
            bench,
            MeasurementRoute(RouteTarget.ZONE, k + 1),
            OutputPath.ZONE_STIMULUS,
            (layout.mic_input, *lobe_inputs),
        )
        _assert_matches(freqs, values[:, 0], bench.paths.s.samples[0, k])
        for row in range(len(lobe_inputs)):
            _assert_matches(freqs, values[:, 1 + row], bench.paths.h.samples[row, k])


@pytest.mark.slow
def test_talker_route_measures_d_and_m() -> None:
    bench = _bench()
    layout = DvsLayout.default_for(_room())
    bench.audio.place_measurement_mic_at_seat(_room().seats[1].id)
    bench.audio.place_talker_simulator(_room().talker_positions[0].id)
    freqs, values = _measure(
        bench,
        MeasurementRoute(RouteTarget.TALKER_SIMULATOR),
        OutputPath.TALKER_SIMULATOR,
        (layout.mic_input, layout.lobe_inputs[_room().lobes[0][1].id]),
    )
    _assert_matches(freqs, values[:, 0], bench.paths.d.samples[1, 0])
    _assert_matches(freqs, values[:, 1], bench.paths.m.samples[0, 0])
