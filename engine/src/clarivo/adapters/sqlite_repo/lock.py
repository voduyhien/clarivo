"""An exclusive lock on a project folder for as long as it is open (review B2, task 3.2).

Only one opener may work on a folder: another one could take a WAV being written for an
orphan and delete it, or save over the first one's changes. The lock is an OS file lock on
``.clarivo.lock`` inside the folder (``flock`` on macOS; ``msvcrt.locking``, that is
``LockFile``, on Windows). The OS releases it when the process ends, even in a crash (Windows
may take a moment), so a stale lock never blocks the engineer for long.

The file itself is never written and never deleted: the lock is the OS lock, not the file's
existence, so do not "clean it up". On a network share the lock is only as good as the
share's locking; whether a macOS ``flock`` and a Windows byte-range lock on the same SMB file
exclude each other is TO VERIFY on a share used from both systems.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Final

from clarivo.ports.errors import ProjectLockedError, ProjectStorageError

LOCK_FILE: Final = ".clarivo.lock"
_LOCKED_BYTES: Final = 1  # Windows locks a byte range; one byte is enough


class FolderLock:
    """A held lock; release it with :meth:`release`."""

    def __init__(self, fd: int, path: Path) -> None:
        """Wrap a locked file descriptor; use :meth:`acquire`."""
        self._fd: int | None = fd
        self._path = path

    @classmethod
    def acquire(cls, folder: Path) -> FolderLock:
        """Lock ``folder`` without waiting.

        Raises:
            ProjectLockedError: If another opener holds it.
            ProjectStorageError: If the lock file cannot be created.
        """
        path = folder / LOCK_FILE
        try:
            fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
        except OSError as error:
            msg = f"cannot create the lock file {path}: {error}"
            raise ProjectStorageError(msg) from error
        try:
            _lock(fd)
        except OSError as error:
            os.close(fd)
            msg = f"the project {folder.name} is open in another Clarivo"
            raise ProjectLockedError(msg) from error
        return cls(fd, path)

    def release(self) -> None:
        """Release the lock; calling it again does nothing."""
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        try:
            _unlock(fd)
        finally:
            os.close(fd)


if sys.platform == "win32":
    import msvcrt

    def _lock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, _LOCKED_BYTES)

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, _LOCKED_BYTES)

else:
    import fcntl

    def _lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)
