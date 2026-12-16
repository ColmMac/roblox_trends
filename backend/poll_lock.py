"""A cross-process lock, so the dashboard and the scheduled updater never poll at the same time."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO

if os.name == "nt":
    import msvcrt
else:
    import fcntl


class PollInProgressError(Exception):
    """Another poll, possibly in another process, holds the lock."""


def _lock_path(db_path: Path) -> Path:
    return db_path.with_name(db_path.name + ".lock")


def _try_lock(file: IO[bytes]) -> bool:
    try:
        if os.name == "nt":
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


@contextmanager
def poll_lock(db_path: Path) -> Iterator[None]:
    """Hold the lock, or raise PollInProgressError. The OS releases it if the process dies."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with _lock_path(db_path).open("ab") as file:
        if not _try_lock(file):
            raise PollInProgressError("another poll is already running")
        try:
            yield
        finally:
            if os.name == "nt":
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(file, fcntl.LOCK_UN)


def poll_in_progress(db_path: Path) -> bool:
    try:
        with poll_lock(db_path):
            return False
    except PollInProgressError:
        return True
