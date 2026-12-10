"""Domain-specific exceptions (CLAUDE.md §4: no generic exceptions, never swallowed)."""


class DomainError(Exception):
    """Base class for every error raised by ``clarivo.domain``."""


class InvalidLengthError(DomainError, ValueError):
    """A length is non-finite or a feet/inches value is out of range."""


class InvalidFormatError(DomainError, ValueError):
    """A display format setting is out of range."""


class InvalidAngleError(DomainError, ValueError):
    """An angle is non-finite or outside its allowed range."""


class InvalidDirectionError(DomainError, ValueError):
    """A direction vector is not a finite unit vector, or cannot be formed."""


class InvalidGeometryError(DomainError, ValueError):
    """A plan shape is degenerate: too few vertices, zero area, self-intersecting, bad size."""


class InvalidLayoutError(DomainError, ValueError):
    """An entity or a set of entities breaks a hard invariant of the room layout."""


class InvalidCalibrationError(DomainError, ValueError):
    """A measurement-mic calibration has a non-finite or impossible value."""


class CalibrationMismatchError(DomainError, ValueError):
    """A calibration is used at a preamp gain other than the one it was made at."""
