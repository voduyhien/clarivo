"""Unit tests for TransferMatrix: complex matrices over frequency with row/column ids (ADR-0010)."""

import math
from uuid import UUID

import numpy as np
import pytest

from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.model.errors import InvalidMatrixError
from clarivo.model.transfer_matrix import TransferMatrix, matmul

FREQS = np.array([0.0, 100.0, 200.0])
LOBES = (LobeId(UUID(int=1)), LobeId(UUID(int=2)))
ZONES = (ZoneId(UUID(int=11)), ZoneId(UUID(int=12)), ZoneId(UUID(int=13)))


def _values(n_rows: int, n_cols: int) -> np.ndarray:
    """Distinct entries so that any permutation mistake shows."""
    n = len(FREQS) * n_rows * n_cols
    return (np.arange(n) + 1j * np.arange(n)[::-1]).reshape(len(FREQS), n_rows, n_cols)


def _h() -> TransferMatrix[LobeId, ZoneId]:
    return TransferMatrix(freqs_hz=FREQS, values=_values(2, 3), row_ids=LOBES, column_ids=ZONES)


class TestValidation:
    def test_valid_matrix_exposes_its_shape(self) -> None:
        h = _h()
        assert h.values.shape == (3, 2, 3)
        assert h.values.dtype == np.complex128
        assert h.n_rows == 2
        assert h.n_columns == 3

    def test_arrays_are_read_only(self) -> None:
        h = _h()
        with pytest.raises(ValueError, match="read-only"):
            h.values[0, 0, 0] = 0.0
        with pytest.raises(ValueError, match="read-only"):
            h.freqs_hz[0] = 1.0

    def test_input_arrays_are_copied(self) -> None:
        values = _values(2, 3)
        h = TransferMatrix(freqs_hz=FREQS, values=values, row_ids=LOBES, column_ids=ZONES)
        values[0, 0, 0] = 999.0
        assert h.values[0, 0, 0] != 999.0

    @pytest.mark.parametrize(
        ("freqs", "values", "rows", "cols"),
        [
            (FREQS, _values(2, 3)[:, :, :2], LOBES, ZONES),  # columns vs column ids
            (FREQS, _values(2, 3)[:, :1, :], LOBES, ZONES),  # rows vs row ids
            (FREQS[:2], _values(2, 3), LOBES, ZONES),  # frequencies vs values
            (FREQS, _values(2, 3)[0], LOBES, ZONES),  # not 3-D
            (FREQS, _values(2, 3), (LOBES[0], LOBES[0]), ZONES),  # duplicate row id
            (FREQS, _values(2, 3), LOBES, (ZONES[0], ZONES[1], ZONES[0])),  # duplicate col id
            (np.array([0.0, 200.0, 100.0]), _values(2, 3), LOBES, ZONES),  # not increasing
            (np.array([-1.0, 100.0, 200.0]), _values(2, 3), LOBES, ZONES),  # negative
            (np.array([]), np.zeros((0, 2, 3)), LOBES, ZONES),  # empty
        ],
    )
    def test_inconsistent_matrix_is_rejected(
        self, freqs: np.ndarray, values: np.ndarray, rows: tuple[UUID, ...], cols: tuple[UUID, ...]
    ) -> None:
        with pytest.raises(InvalidMatrixError):
            TransferMatrix(freqs_hz=freqs, values=values, row_ids=rows, column_ids=cols)

    @pytest.mark.parametrize("bad", [math.nan, math.inf])
    def test_non_finite_values_are_rejected(self, bad: float) -> None:
        values = _values(2, 3)
        values[1, 1, 1] = bad
        with pytest.raises(InvalidMatrixError, match="finite"):
            TransferMatrix(freqs_hz=FREQS, values=values, row_ids=LOBES, column_ids=ZONES)


class TestReordered:
    def test_permutes_rows_and_columns_by_id(self) -> None:
        h = _h()
        rows = (LOBES[1], LOBES[0])
        cols = (ZONES[2], ZONES[0], ZONES[1])

        reordered = h.reordered(row_ids=rows, column_ids=cols)

        assert reordered.row_ids == rows
        assert reordered.column_ids == cols
        np.testing.assert_array_equal(reordered.values, h.values[:, [1, 0], :][:, :, [2, 0, 1]])
        np.testing.assert_array_equal(reordered.freqs_hz, h.freqs_hz)

    def test_unknown_or_missing_ids_are_rejected(self) -> None:
        h = _h()
        with pytest.raises(InvalidMatrixError, match="row"):
            h.reordered(row_ids=(LOBES[0],), column_ids=ZONES)
        with pytest.raises(InvalidMatrixError, match="column"):
            h.reordered(row_ids=LOBES, column_ids=(ZONES[0], ZONES[1], ZoneId(UUID(int=99))))


class TestMatmul:
    def test_aligns_inner_ids_and_multiplies(self) -> None:
        h = _h()  # lobes x zones
        g_values = _values(3, 2)  # zones x lobes, lobes in reverse order
        g = TransferMatrix(
            freqs_hz=FREQS, values=g_values, row_ids=ZONES, column_ids=(LOBES[1], LOBES[0])
        )

        product = matmul(g, h)  # zones x zones

        expected = g_values[:, :, [1, 0]] @ h.values
        np.testing.assert_allclose(product.values, expected, rtol=1e-12)
        assert product.row_ids == ZONES
        assert product.column_ids == ZONES

    def test_mismatched_inner_ids_or_frequencies_are_rejected(self) -> None:
        h = _h()
        g_other = TransferMatrix(
            freqs_hz=FREQS,
            values=_values(3, 2),
            row_ids=ZONES,
            column_ids=(LOBES[0], LobeId(UUID(int=77))),
        )
        with pytest.raises(InvalidMatrixError):
            matmul(g_other, h)
        g_shifted = TransferMatrix(
            freqs_hz=FREQS + 1.0, values=_values(3, 2), row_ids=ZONES, column_ids=LOBES
        )
        with pytest.raises(InvalidMatrixError, match="frequency"):
            matmul(g_shifted, h)

    def test_reordering_to_the_same_order_returns_the_same_object(self) -> None:
        h = _h()
        assert h.reordered(row_ids=LOBES, column_ids=ZONES) is h
