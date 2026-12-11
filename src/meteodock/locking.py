"""Coordinate archive readers with the collector."""

import fcntl
from contextlib import ExitStack
from pathlib import Path


def lock_archive(root: Path, stack: ExitStack, *, shared: bool = False) -> bool:
    path = root / ".lock"
    if shared:
        try:
            lock = stack.enter_context(path.open("rb"))
        except FileNotFoundError:
            return True
    else:
        root.mkdir(parents=True, exist_ok=True)
        lock = stack.enter_context(path.open("a"))
    try:
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        fcntl.flock(lock, mode | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True
