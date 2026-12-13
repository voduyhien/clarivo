"""Exceptions raised through the ports (CLAUDE.md §4: domain-specific, never swallowed)."""


class PortError(Exception):
    """Base class for every error raised by a port or its value objects."""


class InvalidPortValueError(PortError, ValueError):
    """A value object crossing a port has an invalid field."""


class OperationCancelledError(PortError):
    """A long operation stopped because its ``CancelToken`` was cancelled."""


class DeviceConnectionError(PortError):
    """A device connection was lost or could not be opened (Tesira, MXA920, DVS)."""


class DeviceCommandError(PortError):
    """A device refused a command or answered with an error."""


class ProjectNotFoundError(PortError, KeyError):
    """The repository holds no project with the requested id."""


class MeasurementNotFoundError(PortError, KeyError):
    """No stored measurement has the requested id."""


class ProjectStorageError(PortError):
    """A project file or folder cannot be read or written (ADR-0008)."""


class ProjectFormatTooNewError(ProjectStorageError):
    """The project was saved by a newer Clarivo; it is opened by nobody, never overwritten."""


class UnsafeArchiveError(ProjectStorageError):
    """A project archive holds a path outside its folder, a link, or too much data."""


class ProjectLockedError(ProjectStorageError):
    """The project is open in another Clarivo, on this computer or another one on the share."""


class ProjectConflictError(ProjectStorageError):
    """Two folders hold the same project (a copied folder); the engineer must pick one."""
