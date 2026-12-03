"""Model-layer exceptions (CLAUDE.md §4: domain-specific, never swallowed)."""


class ModelError(Exception):
    """Base class for every error raised by ``clarivo.model``."""


class InvalidMatrixError(ModelError, ValueError):
    """A transfer matrix is inconsistent: shape, ids, frequency axis or non-finite values."""


class InvalidDspParameterError(ModelError, ValueError):
    """A DSP setting used to build G is out of range (negative delay, non-finite level)."""
