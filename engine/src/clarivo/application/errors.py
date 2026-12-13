"""Application-layer exceptions (CLAUDE.md §4: domain-specific, never swallowed)."""


class ApplicationError(Exception):
    """Base class for every error raised by ``clarivo.application``."""


class SafetyError(ApplicationError):
    """Base class for refusals by the SafetyGuard (CLAUDE.md §6)."""


class InvalidLevelError(SafetyError, ValueError):
    """A level is non-finite or outside [silence floor, full scale], or a ceiling is too low."""


class LevelAboveCeilingError(SafetyError, ValueError):
    """A requested output level is above the ceiling of its output path; it is never lowered."""


class EmergencyStopActiveError(SafetyError):
    """The E-STOP is tripped; nothing may be authorised until an explicit reset."""


class SafetyProcessNotReadyError(SafetyError):
    """The safety process is lost or has no session to the DSP; the E-STOP cannot mute it."""


class InvalidDetectorInputError(ApplicationError, ValueError):
    """Feedback detector settings are out of range, or an audio block has the wrong shape."""


class InvalidStimulusError(SafetyError, ValueError):
    """A stimulus is silent, not 1-D, non-finite, or does not fit the device."""


class LatencyBudgetError(SafetyError, ValueError):
    """The audio block plus output latency would exceed the E-STOP budget (ADR-0016)."""


class FeedbackMonitorOverrunError(SafetyError):
    """The feedback detector fell behind the audio, so the loop was not watched."""


class MeasurementQualityError(ApplicationError):
    """A measurement cannot be used: too little signal, or no clear direct sound."""


class SerializationError(ApplicationError, ValueError):
    """A value cannot be written as JSON, or JSON cannot be read back as a value."""


class EditorError(ApplicationError):
    """Nothing to undo or redo, or an edit produced no valid project."""


class WorkflowError(ApplicationError):
    """A wizard step that is locked was asked for."""
