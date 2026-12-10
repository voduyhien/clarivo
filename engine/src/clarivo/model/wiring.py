"""Line check from measured arrivals: which loudspeaker an output reaches, polarity and level.

Workflow step ③ (spec 00-overview), decisions B18, L1 and L2 of task 2.6 (proposals accepted
by Hiển on 2026-12-10, to be checked on the bench).

**Which loudspeaker.** Every receiver ``r`` (the M23, or a lobe at its array) hears output ``j``
at ``a[j, r] = d(s_j, r) / c + b_r``: the direct path from the loudspeaker ``s_j`` that ``j``
really drives, plus a latency ``b_r`` of that receiver's chain (Tesira output and input for the
M23, the MXA920 and Dante for a lobe) that is not known in advance. ``b_r`` is the same for every
output, so it is estimated as the median over the outputs of ``a[j, r] - d(expected_j, r) / c``:
with most outputs wired as drawn, a few wrong ones do not move a median. Then each output is
compared with every loudspeaker: the residual RMS over receivers of
``a[j, r] - b_r - d(s, r) / c`` says how well ``s`` explains what was heard.

**Polarity.** At each receiver, the sign of the direct sound is compared with the sign that most
outputs give there; an output that disagrees at most of its receivers is reported inverted. This
assumes every loudspeaker is the same model, so their direct sounds have the same shape.

**Level.** The M23's direct-sound level of each output, with the 1/r spreading of its distance
added back, is compared with the median over the outputs.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Final

from clarivo.domain.devices import SpeakerId
from clarivo.domain.geometry import Point3D
from clarivo.model.constants import SPEED_OF_SOUND_M_S
from clarivo.model.errors import ModelError

# A receiver's latency is estimated from at least this many outputs, so that one wrong output
# cannot set it (the median of three ignores one outlier).
MIN_OUTPUTS_PER_RECEIVER: Final = 3
# An output is judged on at least this many receivers: one arrival time fits every loudspeaker
# on a sphere around it.
MIN_RECEIVERS_PER_OUTPUT: Final = 2
# A loudspeaker explains an output if the residual RMS is at most this. Loudspeaker and mic
# positions come from the drawing; 1 ms is 0.34 m of path error (proposal L2, to verify).
# Whether two loudspeakers can be told apart depends on where the receivers are, not on how
# far apart the loudspeakers are: receivers on a symmetry plane of the layout hear mirror-image
# loudspeakers at the same times. So a finding needs exactly one loudspeaker within tolerance;
# if several fit, the output is reported as not verified, naming them (task 2.6 review B1).
ARRIVAL_TOLERANCE_S: Final = 0.001
# Decision L2 (proposal): a level more than this from the median is reported.
LEVEL_TOLERANCE_DB: Final = 6.0
# Polarity: an output's sign is compared at receivers where at least this many outputs agree.
MIN_OUTPUTS_FOR_MAJORITY: Final = 3


class WiringVerdict(Enum):
    """What the arrivals say about one output."""

    AS_DRAWN = "as_drawn"  # its own loudspeaker, and no other, explains the arrivals
    REACHES_OTHER = "reaches_other"  # exactly one other loudspeaker does
    UNVERIFIED = "unverified"  # too few receivers, no loudspeaker fits, or several do


class PolarityVerdict(Enum):
    """The sign of one output's direct sound against the other outputs'."""

    SAME = "same"
    INVERTED = "inverted"
    UNVERIFIED = "unverified"


@dataclass(frozen=True, slots=True)
class WiringFinding:
    """Which loudspeaker one output reaches.

    Attributes:
        verdict: The finding.
        reached: The one loudspeaker that explains the arrivals, if exactly one does.
        residual_s: RMS residual of the expected loudspeaker, or None if not judged.
        n_receivers: Receivers the finding rests on.
        fitting: Every loudspeaker within tolerance; several mean the receivers cannot tell
            them apart (move the M23 off the layout's symmetry plane).
    """

    verdict: WiringVerdict
    reached: SpeakerId | None
    residual_s: float | None
    n_receivers: int
    fitting: tuple[SpeakerId, ...] = ()


@dataclass(frozen=True, slots=True)
class LevelFinding:
    """One output's direct-sound level against the others.

    Attributes:
        deviation_db: Distance-corrected level minus the median of all outputs.
        out_of_tolerance: True if ``|deviation_db| > LEVEL_TOLERANCE_DB``.
    """

    deviation_db: float
    out_of_tolerance: bool


def angle_deg(at: Point3D, aim: Point3D, target: Point3D) -> float:
    """Angle at ``at`` between the directions to ``aim`` and to ``target``; inf if degenerate."""

    def vector(a: Point3D, b: Point3D) -> tuple[float, float, float]:
        return (b.x.value_m - a.x.value_m, b.y.value_m - a.y.value_m, b.z.value_m - a.z.value_m)

    u, v = vector(at, aim), vector(at, target)
    norm = math.hypot(*u) * math.hypot(*v)
    if norm == 0.0:
        return math.inf
    cosine = sum(a * b for a, b in zip(u, v, strict=True)) / norm
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def nearest_lobes[A: Hashable](
    lobes: Sequence[tuple[A, Point3D, Point3D]], target: Point3D, *, max_angle_deg: float
) -> dict[A, int]:
    """Per array, the index of the lobe aimed closest to ``target``, if within ``max_angle_deg``.

    A lobe aimed away from a loudspeaker smears or rejects its direct sound, and the first
    arrival may then land on a reflection (task 2.6, review of PR 1). Ceiling loudspeakers sit
    at an array's horizon while its lobes look down at seats, so no lobe has them in its beam;
    the lobe aimed closest stands for its array (decision L13, to verify on the bench). On a
    tie the first lobe wins.

    Args:
        lobes: ``(array, array position, lobe aim point)`` for each lobe.
        target: The loudspeaker.
        max_angle_deg: Largest angle between a lobe's aim and the loudspeaker.

    Returns:
        Array -> index into ``lobes``; arrays without a lobe close enough are left out.
    """
    best: dict[A, tuple[float, int]] = {}
    for index, (array, at, aim) in enumerate(lobes):
        angle = angle_deg(at, aim, target)
        if angle <= max_angle_deg and angle < best.get(array, (math.inf, -1))[0]:
            best[array] = (angle, index)
    return {array: index for array, (_, index) in best.items()}


def reached_distances_m(
    *,
    expected: Mapping[int, SpeakerId],
    wiring: Mapping[int, WiringFinding],
    speakers: Mapping[SpeakerId, Point3D],
    mic: Point3D,
    outputs: Iterable[int],
) -> dict[int, float]:
    """Distance from the M23 to the loudspeaker each output really reaches, for ``check_levels``.

    The level comes from the loudspeaker the cable reaches, so a swapped output is corrected
    by that loudspeaker's distance; without a clear finding, the drawing's loudspeaker is used.
    """
    distances = {}
    for j in outputs:
        finding = wiring.get(j)
        speaker = expected[j]
        if finding is not None and finding.verdict is WiringVerdict.REACHES_OTHER:
            speaker = finding.reached or speaker
        distances[j] = speakers[speaker].distance_to(mic).value_m
    return distances


def _delay_s(a: Point3D, b: Point3D) -> float:
    return a.distance_to(b).value_m / SPEED_OF_SOUND_M_S


def check_wiring[K: Hashable](
    *,
    expected: Mapping[int, SpeakerId],
    speakers: Mapping[SpeakerId, Point3D],
    receivers: Mapping[K, Point3D],
    arrivals_s: Mapping[int, Mapping[K, float]],
) -> dict[int, WiringFinding]:
    """Find which loudspeaker each output drives, from first arrivals at several receivers.

    Args:
        expected: The loudspeaker each output drives in the drawing (outputs feeding one
            loudspeaker only; shared outputs are checked by hand, B18).
        speakers: Positions of the candidate loudspeakers.
        receivers: Positions of the receivers (the M23, each lobe's array).
        arrivals_s: For each output, the first arrival at each receiver where it could be
            measured (from the loopback; any constant per receiver is allowed).

    Returns:
        One finding per output in ``expected``.

    Raises:
        ModelError: If an output, loudspeaker or receiver is unknown.
    """
    _require_known(expected, speakers, receivers, arrivals_s)
    offsets: dict[K, float] = {}
    for r, position in receivers.items():
        lags = [
            arrivals_s[j][r] - _delay_s(speakers[expected[j]], position)
            for j in expected
            if r in arrivals_s.get(j, {})
        ]
        if len(lags) >= MIN_OUTPUTS_PER_RECEIVER:
            offsets[r] = statistics.median(lags)
    findings = {}
    for j, own in expected.items():
        heard = {r: a for r, a in arrivals_s.get(j, {}).items() if r in offsets}
        if len(heard) < MIN_RECEIVERS_PER_OUTPUT:
            findings[j] = WiringFinding(WiringVerdict.UNVERIFIED, None, None, len(heard))
            continue

        def residual(speaker: SpeakerId, heard: Mapping[K, float] = heard) -> float:
            errors = [
                a - offsets[r] - _delay_s(speakers[speaker], receivers[r]) for r, a in heard.items()
            ]
            return math.sqrt(sum(e * e for e in errors) / len(errors))

        own_residual = residual(own)
        fitting = tuple(s for s in speakers if residual(s) <= ARRIVAL_TOLERANCE_S)
        if fitting == (own,):
            verdict, reached = WiringVerdict.AS_DRAWN, own
        elif len(fitting) == 1:
            verdict, reached = WiringVerdict.REACHES_OTHER, fitting[0]
        else:
            verdict, reached = WiringVerdict.UNVERIFIED, None
        findings[j] = WiringFinding(verdict, reached, own_residual, len(heard), fitting)
    return findings


def check_polarity[K: Hashable](signs: Mapping[int, Mapping[K, int]]) -> dict[int, PolarityVerdict]:
    """Compare each output's direct-sound sign with the other outputs', receiver by receiver.

    Args:
        signs: For each output, the sign (+1 or -1) of its direct sound at each receiver where
            it was clear.

    Returns:
        One verdict per output in ``signs``.

    Raises:
        ModelError: If a sign is not +1 or -1.
    """
    if any(sign not in (1, -1) for per_output in signs.values() for sign in per_output.values()):
        msg = "signs must be +1 or -1"
        raise ModelError(msg)
    majority: dict[K, int] = {}
    receivers = {r for per_output in signs.values() for r in per_output}
    for r in receivers:
        votes = [per_output[r] for per_output in signs.values() if r in per_output]
        total = sum(votes)
        if len(votes) >= MIN_OUTPUTS_FOR_MAJORITY and total != 0:
            majority[r] = 1 if total > 0 else -1
    verdicts = {}
    for j, per_output in signs.items():
        agree = [per_output[r] == majority[r] for r in per_output if r in majority]
        if not agree or 2 * sum(agree) == len(agree):
            verdicts[j] = PolarityVerdict.UNVERIFIED
        elif 2 * sum(agree) > len(agree):
            verdicts[j] = PolarityVerdict.SAME
        else:
            verdicts[j] = PolarityVerdict.INVERTED
    return verdicts


def check_levels(
    *,
    levels_db: Mapping[int, float],
    distances_m: Mapping[int, float],
) -> dict[int, LevelFinding]:
    """Compare each output's distance-corrected direct-sound level with the median.

    Args:
        levels_db: Direct-sound level of each output at the M23, in dB (any common reference).
        distances_m: Distance from the loudspeaker each output reaches to the M23.

    Returns:
        One finding per output in ``levels_db``.

    Raises:
        ModelError: If a level or distance is missing, not finite or not positive.
    """
    if set(levels_db) != set(distances_m):
        msg = "levels_db and distances_m must name the same outputs"
        raise ModelError(msg)
    if not levels_db:
        return {}
    corrected = {}
    for j, level in levels_db.items():
        distance = distances_m[j]
        if not (math.isfinite(level) and math.isfinite(distance) and distance > 0.0):
            msg = f"output {j}: level {level!r} dB at {distance!r} m is not usable"
            raise ModelError(msg)
        corrected[j] = level + 20.0 * math.log10(distance)
    median = statistics.median(corrected.values())
    return {
        j: LevelFinding(value - median, abs(value - median) > LEVEL_TOLERANCE_DB)
        for j, value in corrected.items()
    }


def _require_known[K: Hashable](
    expected: Mapping[int, SpeakerId],
    speakers: Mapping[SpeakerId, Point3D],
    receivers: Mapping[K, Point3D],
    arrivals_s: Mapping[int, Mapping[K, float]],
) -> None:
    missing = [s for s in expected.values() if s not in speakers]
    if missing:
        msg = f"unknown loudspeakers {missing}"
        raise ModelError(msg)
    unknown_outputs = set(arrivals_s) - set(expected)
    if unknown_outputs:
        msg = f"arrivals for outputs not in expected: {sorted(unknown_outputs)}"
        raise ModelError(msg)
    unknown = {r for per_output in arrivals_s.values() for r in per_output} - set(receivers)
    if unknown:
        msg = f"arrivals at unknown receivers: {unknown}"
        raise ModelError(msg)
    bad = [
        a for per_output in arrivals_s.values() for a in per_output.values() if not math.isfinite(a)
    ]
    if bad:
        msg = f"arrivals must be finite, got {bad}"
        raise ModelError(msg)
