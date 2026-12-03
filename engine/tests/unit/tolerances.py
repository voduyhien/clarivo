"""Shared numeric tolerances for unit tests (CLAUDE.md §5: every tolerance is justified)."""

from typing import Final

# Expected values in the geometry/layout tests come from a handful of float operations on exact
# inputs, so the only error is IEEE-754 rounding (~1e-15 in metres or degrees). 1e-9 is far above
# that and far below anything physically meaningful (1 nm, 1e-9 deg).
ROUNDING_TOLERANCE: Final = 1e-9
