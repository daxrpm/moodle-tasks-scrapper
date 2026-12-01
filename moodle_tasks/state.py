"""Local state shared by the sync and the reminder jobs.

Writes are atomic and every access takes a short exclusive lock, so the two
jobs can run at the same time without losing each other's updates.
"""
from __future__ import annotations

import copy
import fcntl
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


class StateError(RuntimeError):
    pass


class AlreadyRunning(RuntimeError):
    pass


def empty_state() -> dict:
    return {"version": 1, "activities": {}, "projects": {}}


class State:
    def __init__(self, path: Path):
        self.path = Path(path)

    @contextmanager
    def _flock(self, suffix: str, blocking: bool) -> Iterator[None]:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(f"{self.path}{suffix}", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            except BlockingIOError:
                raise AlreadyRunning("Ya hay una ejecución en curso") from None
            yield
        finally:
            os.close(fd)  # closing the descriptor releases the lock

    def _read(self) -> dict:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return empty_state()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            raise StateError(f"Estado corrupto en {self.path}: {e}") from None
        if not isinstance(data, dict) or data.get("version") != 1:
            raise StateError(f"Formato de estado desconocido en {self.path}")
        return data

    def _write(self, data: dict) -> None:
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    @contextmanager
    def locked(self) -> Iterator[dict]:
        """Exclusive access; changes are saved when the block ends without error.
        Nothing is written when nothing changed (reminders poll every minute)."""
        with self._flock(".lock", blocking=True):
            data = self._read()
            before = json.dumps(data, sort_keys=True)
            yield data
            if json.dumps(data, sort_keys=True) != before:
                self._write(data)

    @contextmanager
    def run_lock(self) -> Iterator[None]:
        """Held for a whole run so two syncs never overlap."""
        with self._flock(".run", blocking=False):
            yield

    def snapshot(self) -> dict:
        with self._flock(".lock", blocking=True):
            return copy.deepcopy(self._read())


class MemoryState(State):
    """Same interface, no disk: for tests and dry runs."""

    def __init__(self, data: dict | None = None):
        self.data = data if data is not None else empty_state()

    @contextmanager
    def locked(self) -> Iterator[dict]:
        yield self.data

    @contextmanager
    def run_lock(self) -> Iterator[None]:
        yield

    def snapshot(self) -> dict:
        return copy.deepcopy(self.data)
