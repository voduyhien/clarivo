"""Application-layer exceptions (CLAUDE.md §4: domain-specific, never swallowed)."""


class ApplicationError(Exception):
    """Base class for every error raised by ``clarivo.application``."""


class SafetyError(ApplicationError):
    """Base class for refusals by the SafetyGuard (CLAUDE.md §6)."""


class InvalidLevelError(SafetyError, ValueError):
    """A level or ceiling is non-finite, above full scale or at/below the silence floor."""


class LevelAboveCeilingError(SafetyError, ValueError):
    """A requested output level is above the ceiling of its output path; it is never lowered."""


class EmergencyStopActiveError(SafetyError):
    """The E-STOP is tripped; nothing may be authorised until an explicit reset."""
