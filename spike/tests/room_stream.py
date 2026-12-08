"""A fake ``sounddevice`` whose stream is a room: the Scarlett loop really closes through it.

Every output sample comes back at the inputs after a known round trip: unchanged at the
loopback, through a known FIR (loudspeaker + room + microphone) at each microphone, plus white
room noise. The round trip is at least one block, so each input block depends only on output
blocks already written and the closed loop is computed exactly, block by block.

The stream runs as fast as the reader keeps up: before each block it waits while the reader is
more than ``PACE_BLOCKS`` behind, so the tests run faster than real time without ever tripping
the lag watchdog of an open loop. It reads the backlog from the callback's owner (the
``ScarlettLoop`` whose bound method the callback is).
"""

import threading
import time
import types
from collections.abc import Callable, Iterator, Mapping
from typing import Any, ClassVar

import numpy as np
import scipy.signal

FS_HZ = 48_000.0
# Room: noise at every microphone, -60 dBFS RMS (as the simulated loop of bench.loop_sim).
NOISE_RMS = 1e-3
# Round trip of the device: 33.69 ms, as measured on the Scarlett 18i20 (2026-12-07 report).
ROUND_TRIP_SAMPLES = 1_617
PACE_BLOCKS = 2
_PACE_SLEEP_S = 0.0002


def room_ir(
    *,
    direct_ms: float,
    gain: float,
    seed: int,
    length_s: float = 0.05,
    resonance_hz: float | None = None,
) -> np.ndarray:
    """Direct sound plus a decaying tail, band-passed 100 Hz - 8 kHz like a loudspeaker.

    With ``resonance_hz`` a loudspeaker resonance (``iirpeak`` with Q = 4, added at unit gain:
    +6 dB, 250 Hz wide at 1 kHz) makes one ring frequency stand out; without it a random tail
    often has two phase crossings within 0.1 dB, and which one rings is then up to the noise.
    """
    n = round(length_s * FS_HZ)
    rng = np.random.default_rng(seed)
    ir = np.zeros(n)
    ir[round(direct_ms * FS_HZ / 1e3)] = gain
    t = np.arange(n) / FS_HZ
    # 60 dB in 0.2 s; the tail starts 20 dB under the direct sound.
    ir += 0.1 * gain * rng.normal(0.0, 1.0, n) * 10 ** (-3 * t / 0.2) * (t > direct_ms / 1e3)
    sos = scipy.signal.butter(4, (100.0, 8_000.0), btype="bandpass", fs=FS_HZ, output="sos")
    filtered: np.ndarray = scipy.signal.sosfilt(sos, ir)
    if resonance_hz is not None:
        b, a = scipy.signal.iirpeak(resonance_hz, 4.0, fs=FS_HZ)
        filtered = filtered + scipy.signal.lfilter(b, a, filtered)
    return filtered


class CallbackStop(Exception):  # noqa: N818 - sounddevice's name
    pass


class CallbackAbort(Exception):  # noqa: N818 - sounddevice's name
    pass


class RoomStream:
    """Minimal ``sounddevice.Stream`` closing the loop through ``irs``."""

    instances: ClassVar[list["RoomStream"]] = []
    # Settings of the next stream, set by the test.
    irs: ClassVar[Mapping[int, np.ndarray]] = {}  # input column -> FIR from the output
    loopback: ClassVar[int] = 2
    output: ClassVar[int] = 0
    output_latency_s: ClassVar[float] = 0.005
    stall: ClassVar[bool] = False
    status: ClassVar[Iterator[str]] = iter(())
    seed: ClassVar[int] = 0
    # Once this returns True the round trip grows by `slip_samples`, once (a device re-buffering).
    # A condition, not a block count: the idle stream is not paced, so a block count races the
    # session on a slow machine.
    slip_when: ClassVar[Callable[[], bool] | None] = None
    slip_samples: ClassVar[int] = 0
    # The loopback path: Output 2 level and Line In 3 gain, set by hand, not 0 dB in general.
    loopback_gain: ClassVar[float] = 1.0
    # Deliver one input column too few: the callback fails on it.
    bad_input: ClassVar[bool] = False

    def __init__(
        self,
        *,
        channels: tuple[int, int],
        blocksize: int,
        callback: Callable[..., None],
        **kwargs: Any,
    ) -> None:
        self.n_in, self.n_out = channels
        self.block = blocksize
        self.callback = callback
        self.latency = (0.005, RoomStream.output_latency_s)
        self.outputs: list[np.ndarray] = []
        self.started = self.stopped = self.closed = False
        self._halt = threading.Event()
        self._thread: threading.Thread | None = None
        self.error: BaseException | None = None
        RoomStream.instances.append(self)

    def start(self) -> None:
        self.started = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _pace(self) -> None:
        owner = getattr(self.callback, "__self__", None)
        while (
            owner is not None
            and owner.backlog_frames > PACE_BLOCKS * self.block
            and not self._halt.is_set()
        ):
            time.sleep(_PACE_SLEEP_S)

    def _run(self) -> None:
        if RoomStream.stall:
            return
        rng = np.random.default_rng(RoomStream.seed)
        block = self.block
        assert block <= ROUND_TRIP_SAMPLES
        # The last ROUND_TRIP_SAMPLES output samples, oldest first: the next input block hears
        # the first `block` of them.
        history = np.zeros(ROUND_TRIP_SAMPLES)
        states = {col: np.zeros(ir.size - 1) for col, ir in RoomStream.irs.items()}
        slipped = False
        try:
            while not self._halt.is_set():
                self._pace()
                if not slipped and RoomStream.slip_when is not None and RoomStream.slip_when():
                    history = np.concatenate([np.zeros(RoomStream.slip_samples), history])
                    slipped = True
                arriving = history[:block].copy()
                indata = np.zeros((block, self.n_in), dtype=np.float32)
                indata[:, RoomStream.loopback] = RoomStream.loopback_gain * arriving
                for col, ir in RoomStream.irs.items():
                    y, states[col] = scipy.signal.lfilter(ir, np.ones(1), arriving, zi=states[col])
                    indata[:, col] = y + rng.normal(0.0, NOISE_RMS, block)
                outdata = np.full((block, self.n_out), 9.0, dtype=np.float32)
                if RoomStream.bad_input:
                    indata = indata[:, :-1]
                self.callback(indata, outdata, block, None, next(RoomStream.status, ""))
                self.outputs.append(outdata.copy())
                history = np.concatenate([history[block:], outdata[:, RoomStream.output]])
            # Once stopped, render one more block, as a real device plays out what it is given
            # after the stop: the tests check that this block, rendered after the session
            # muted the loop, is silent (a block already in flight at the trip may not be).
            outdata = np.full((block, self.n_out), 9.0, dtype=np.float32)
            indata = np.zeros((block, self.n_in), dtype=np.float32)
            if RoomStream.bad_input:
                indata = indata[:, :-1]
            self.callback(indata, outdata, block, None, "")
            self.outputs.append(outdata.copy())
        except (CallbackStop, CallbackAbort) as exc:
            self.error = exc

    def stop(self) -> None:
        self.stopped = True
        self._halt.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    def close(self) -> None:
        self.closed = True


def fake_sounddevice() -> types.ModuleType:
    """A ``sounddevice`` module with one Scarlett 18i20 and the room stream; resets the room."""
    module = types.ModuleType("sounddevice")
    module.CallbackStop = CallbackStop  # type: ignore[attr-defined]
    module.CallbackAbort = CallbackAbort  # type: ignore[attr-defined]
    module.Stream = RoomStream  # type: ignore[attr-defined]
    module.query_devices = lambda: [  # type: ignore[attr-defined]
        {"name": "Scarlett 18i20 USB", "max_input_channels": 20, "max_output_channels": 20}
    ]
    RoomStream.instances = []
    RoomStream.output_latency_s = 0.005
    RoomStream.stall = False
    RoomStream.status = iter(())
    RoomStream.seed = 0
    RoomStream.slip_when = None
    RoomStream.slip_samples = 0
    RoomStream.bad_input = False
    RoomStream.loopback_gain = 1.0
    return module
