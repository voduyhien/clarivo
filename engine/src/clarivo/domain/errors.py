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
