"""The DSP matrix G (zone x lobe), computed from Tesira settings read back over TTP (ADR-0010).

G contains everything inside Tesira from a lobe input to ``CL_ZoneSum`` (B17). Phase 1 models
the gain stages and delays (decision 1.2-Q1, 2026-12-03):

``G[f, z, l] = 10^((in_l + xp_zl + master + zone_z) / 20) · exp(-j·2·pi·f·(tau_zl + tau_common))``

- ``in_l``: ``CL_InGain`` of lobe l; ``xp_zl``, ``tau_zl``: level and delay of the ``CL_Matrix``
  crosspoint (zone z, lobe l); ``master``: ``CL_Master``; ``zone_z``: ``CL_ZoneLevel_<z>``.
- ``tau_common``: Dante receive plus Tesira processing latency, one constant for every channel,
  measured in task 1.3 through the electrical G test path.
- The limiter is unity gain (B16). Not modelled until the Tesira filter formulas
  are verified (1.2-Q1): ``CL_InFilter``, ``CL_ZonePEQ``, the
  gate (``CL_Gate``) and the mute buttons of ``CL_InGain``, ``CL_Master`` and the crosspoints.
  A muted stage is expressed by leaving its crosspoints out.
- "Every lobe open" is one configuration, **not** a worst case: with complex paths, closing a
  lobe can remove a path that partly cancelled another and so *lower* the margin. Gated
  subsets of lobes must be analysed one by one (as task 1.5 does for ring-out; ADR-0010,
  decision 1.2-N1).

The phase follows the rfft convention of CLAUDE.md §4: a positive delay gives a phase that
decreases with frequency.
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType

import numpy as np
from numpy.typing import NDArray

from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.model.errors import InvalidDspParameterError
from clarivo.model.transfer_matrix import TransferMatrix, require_valid_freqs_hz

_MS_PER_S = 1_000.0


def _require_finite(value: float, what: str) -> None:
    if not math.isfinite(value):
        msg = f"{what} must be finite, got {value!r}"
        raise InvalidDspParameterError(msg)


def _require_delay(value_ms: float, what: str) -> None:
    if not (math.isfinite(value_ms) and value_ms >= 0.0):
        msg = f"{what} must be finite and >= 0 ms, got {value_ms!r}"
        raise InvalidDspParameterError(msg)


@dataclass(frozen=True, slots=True)
class Crosspoint:
    """An active crosspoint of ``CL_Matrix`` (Matrix Mixer with Delay).

    A crosspoint that is off has no ``Crosspoint`` at all, and contributes exactly zero. A very
    low level (e.g. -100 dB) is kept as that level, not treated as off (decision 1.2-Q3).

    Attributes:
        level_db: Crosspoint level in dB.
        delay_ms: Crosspoint delay in ms, >= 0.
    """

    level_db: float
    delay_ms: float

    def __post_init__(self) -> None:
        _require_finite(self.level_db, "crosspoint level_db")
        _require_delay(self.delay_ms, "crosspoint delay_ms")


@dataclass(frozen=True, slots=True)
class DspMatrixSettings:
    """DSP settings that make up G. Ids not listed in a mapping default to 0 dB.

    Attributes:
        crosspoints: Active crosspoints by ``(zone, lobe)``; missing pairs are off.
        input_gain_db: ``CL_InGain`` per lobe.
        master_db: ``CL_Master`` level (the whole voice-lift branch).
        zone_level_db: ``CL_ZoneLevel_<k>`` per zone.
        common_latency_ms: Dante receive + Tesira processing latency, >= 0.
    """

    crosspoints: Mapping[tuple[ZoneId, LobeId], Crosspoint]
    input_gain_db: Mapping[LobeId, float] = field(default_factory=dict)
    master_db: float = 0.0
    zone_level_db: Mapping[ZoneId, float] = field(default_factory=dict)
    common_latency_ms: float = 0.0

    def __post_init__(self) -> None:
        _require_finite(self.master_db, "master_db")
        _require_delay(self.common_latency_ms, "common_latency_ms")
        for lobe, gain_db in self.input_gain_db.items():
            _require_finite(gain_db, f"input_gain_db of lobe {lobe}")
        for zone, level_db in self.zone_level_db.items():
            _require_finite(level_db, f"zone_level_db of zone {zone}")
        # Read-only copies: frozen does not stop a caller mutating the dicts it passed in.
        object.__setattr__(self, "crosspoints", MappingProxyType(dict(self.crosspoints)))
        object.__setattr__(self, "input_gain_db", MappingProxyType(dict(self.input_gain_db)))
        object.__setattr__(self, "zone_level_db", MappingProxyType(dict(self.zone_level_db)))


def _require_known(ids: Iterable[Hashable], known: set[Hashable], what: str) -> None:
    unknown = set(ids) - known
    if unknown:
        msg = f"settings refer to unknown {what} ids: {sorted(map(str, unknown))}"
        raise InvalidDspParameterError(msg)


def lobe_to_zone(
    settings: DspMatrixSettings,
    *,
    zone_ids: Sequence[ZoneId],
    lobe_ids: Sequence[LobeId],
    freqs_hz: NDArray[np.float64],
) -> TransferMatrix[ZoneId, LobeId]:
    """Compute G(f), shape ``(n_freqs, n_zones, n_lobes)``.

    Args:
        settings: DSP settings read back from Tesira.
        zone_ids: Row order (zones).
        lobe_ids: Column order (lobes).
        freqs_hz: Frequency axis, usually that of the measured H.

    Returns:
        G with rows ``zone_ids`` and columns ``lobe_ids``.

    Raises:
        InvalidDspParameterError: If the settings mention a zone or lobe not in the id lists.
        InvalidMatrixError: If the ids or the frequency axis are invalid.
    """
    freqs = require_valid_freqs_hz(freqs_hz)
    known_zones: set[Hashable] = set(zone_ids)
    known_lobes: set[Hashable] = set(lobe_ids)
    _require_known((zone for zone, _ in settings.crosspoints), known_zones, "zone")
    _require_known((lobe for _, lobe in settings.crosspoints), known_lobes, "lobe")
    _require_known(settings.input_gain_db, known_lobes, "lobe")
    _require_known(settings.zone_level_db, known_zones, "zone")

    values = np.zeros((freqs.size, len(zone_ids), len(lobe_ids)), dtype=np.complex128)
    for z, zone in enumerate(zone_ids):
        for l_index, lobe in enumerate(lobe_ids):
            crosspoint = settings.crosspoints.get((zone, lobe))
            if crosspoint is None:
                continue
            level_db = (
                settings.input_gain_db.get(lobe, 0.0)
                + crosspoint.level_db
                + settings.master_db
                + settings.zone_level_db.get(zone, 0.0)
            )
            delay_s = (crosspoint.delay_ms + settings.common_latency_ms) / _MS_PER_S
            values[:, z, l_index] = 10.0 ** (level_db / 20.0) * np.exp(
                -2j * np.pi * freqs * delay_s
            )
    return TransferMatrix(
        freqs_hz=freqs, values=values, row_ids=tuple(zone_ids), column_ids=tuple(lobe_ids)
    )
