"""Prevent overlap between scheduled collection and a manual run."""

import fcntl
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def collection_lock(storage_root: str | Path, directory: str):
    path = Path(storage_root) / "monitoring" / directory / "refresh.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
