"""One mutating sru command at a time per workspace.

``.sru.toml`` and the upload ledger are read, changed and rewritten, so two
concurrent commands could lose each other's updates or upload the same file
twice.  The lock is an advisory ``flock`` that the kernel drops when the
process exits, so a crashed command never leaves a stale lock behind.
"""

from __future__ import annotations

import fcntl
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .errors import BusyError

LOCK_RELPATH = Path(".sru-state") / "lock"


@contextmanager
def workspace_lock(root: Path) -> Iterator[None]:
    path = root / LOCK_RELPATH
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BusyError(
                f"Another sru command is already running in {root}",
                hint="Wait for it to finish, then rerun this command.",
            ) from None
        yield
    finally:
        os.close(fd)
