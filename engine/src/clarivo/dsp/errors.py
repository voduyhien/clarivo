"""Signal-processing exceptions (CLAUDE.md §4: domain-specific, never swallowed)."""


class DspError(Exception):
    """Base class for every error raised by ``clarivo.dsp``."""


class InvalidSignalError(DspError, ValueError):
    """A signal is empty, non-finite, has the wrong number of dimensions or mismatched lengths."""


class InvalidParameterError(DspError, ValueError):
    """A processing parameter is out of range (frequency, duration, fade, factor)."""
