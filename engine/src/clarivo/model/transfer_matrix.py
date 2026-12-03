"""Complex transfer matrices over frequency, labelled with row and column ids (ADR-0010).

Conventions (CLAUDE.md §1, §4; ``docs/spec/glossary.md``): rows = destination, columns = source;
``values`` has shape ``(n_freqs, n_rows, n_columns)`` with frequency as the leading axis and is
always paired with ``freqs_hz``. Row and column ids are domain ids (``LobeId``, ``ZoneId``,
``SeatId``, ``TalkerPositionId``), so the meaning of a row is never guessed from its index.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.model.errors import InvalidMatrixError

_VALUES_NDIM: Final = 3


def _require_unique(ids: tuple[Hashable, ...], what: str) -> None:
    if len(set(ids)) != len(ids):
        msg = f"{what} ids must be unique, got {ids}"
        raise InvalidMatrixError(msg)


def require_valid_freqs_hz(freqs_hz: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return a float64 copy of a frequency axis after checking it.

    Args:
        freqs_hz: Frequency axis.

    Returns:
        The axis as a new float64 array.

    Raises:
        InvalidMatrixError: Unless it is non-empty, 1-D, finite, non-negative and strictly
            increasing.
    """
    freqs = np.array(freqs_hz, dtype=np.float64)
    if freqs.ndim != 1 or freqs.size == 0:
        msg = f"freqs_hz must be a non-empty 1-D array, got shape {freqs.shape}"
        raise InvalidMatrixError(msg)
    if not (np.all(np.isfinite(freqs)) and freqs[0] >= 0.0 and np.all(np.diff(freqs) > 0)):
        msg = "freqs_hz must be finite, non-negative and strictly increasing"
        raise InvalidMatrixError(msg)
    return freqs


def _indices(current: tuple[Hashable, ...], wanted: Sequence[Hashable], what: str) -> list[int]:
    if len(wanted) != len(current) or set(wanted) != set(current):
        msg = f"{what} ids {tuple(wanted)} are not a permutation of {current}"
        raise InvalidMatrixError(msg)
    position = {item: i for i, item in enumerate(current)}
    return [position[item] for item in wanted]


@dataclass(frozen=True, slots=True, eq=False)
class TransferMatrix[RowId: Hashable, ColumnId: Hashable]:
    """A matrix of complex transfer functions, one per (row, column) pair.

    The arrays are copied on construction and made read-only.

    Attributes:
        freqs_hz: Frequency axis, shape ``(n_freqs,)``, non-negative and strictly increasing.
        values: Complex FS/FS ratios, shape ``(n_freqs, n_rows, n_columns)``, all finite.
        row_ids: Id of each row (destination), unique.
        column_ids: Id of each column (source), unique.
    """

    freqs_hz: NDArray[np.float64]
    values: NDArray[np.complex128]
    row_ids: tuple[RowId, ...]
    column_ids: tuple[ColumnId, ...]

    def __post_init__(self) -> None:
        freqs = require_valid_freqs_hz(self.freqs_hz)
        values = np.array(self.values, dtype=np.complex128)
        object.__setattr__(self, "row_ids", tuple(self.row_ids))
        object.__setattr__(self, "column_ids", tuple(self.column_ids))
        expected = (freqs.size, len(self.row_ids), len(self.column_ids))
        if values.ndim != _VALUES_NDIM or values.shape != expected:
            msg = (
                f"values must have shape (n_freqs, n_rows, n_columns) = {expected}, "
                f"got {values.shape}"
            )
            raise InvalidMatrixError(msg)
        if not np.all(np.isfinite(values)):
            msg = "values must be finite (no NaN or infinity)"
            raise InvalidMatrixError(msg)
        _require_unique(self.row_ids, "row")
        _require_unique(self.column_ids, "column")
        freqs.setflags(write=False)
        values.setflags(write=False)
        object.__setattr__(self, "freqs_hz", freqs)
        object.__setattr__(self, "values", values)

    @property
    def n_rows(self) -> int:
        """Number of rows (destinations)."""
        return len(self.row_ids)

    @property
    def n_columns(self) -> int:
        """Number of columns (sources)."""
        return len(self.column_ids)

    def reordered(
        self, *, row_ids: Sequence[RowId], column_ids: Sequence[ColumnId]
    ) -> TransferMatrix[RowId, ColumnId]:
        """Return the same matrix with rows and columns in the given id order.

        Args:
            row_ids: A permutation of ``self.row_ids``.
            column_ids: A permutation of ``self.column_ids``.

        Returns:
            The reordered matrix; ``self`` itself if the order is unchanged (it is immutable).

        Raises:
            InvalidMatrixError: If either sequence is not a permutation of the current ids.
        """
        if tuple(row_ids) == self.row_ids and tuple(column_ids) == self.column_ids:
            return self
        rows = _indices(self.row_ids, row_ids, "row")
        columns = _indices(self.column_ids, column_ids, "column")
        return TransferMatrix(
            freqs_hz=self.freqs_hz,
            values=self.values[:, rows, :][:, :, columns],
            row_ids=tuple(row_ids),
            column_ids=tuple(column_ids),
        )


def matmul[RowId: Hashable, InnerId: Hashable, ColumnId: Hashable](
    a: TransferMatrix[RowId, InnerId], b: TransferMatrix[InnerId, ColumnId]
) -> TransferMatrix[RowId, ColumnId]:
    """Return ``a·b`` at every frequency, aligning ``b``'s rows to ``a``'s columns by id.

    This is the composition of two transfer stages (source -> inner -> destination), e.g.
    ``G·H`` or the terms of the closed loop ``S·(I - G·H)^-1·G·M``.

    Raises:
        InvalidMatrixError: If the frequency axes differ or the inner id sets do not match.
    """
    if a.freqs_hz.shape != b.freqs_hz.shape or not np.array_equal(a.freqs_hz, b.freqs_hz):
        msg = "matrices must share the same frequency axis"
        raise InvalidMatrixError(msg)
    b_aligned = b.reordered(row_ids=a.column_ids, column_ids=b.column_ids)
    return TransferMatrix(
        freqs_hz=a.freqs_hz,
        values=a.values @ b_aligned.values,
        row_ids=a.row_ids,
        column_ids=b.column_ids,
    )
