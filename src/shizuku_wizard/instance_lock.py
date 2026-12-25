"""Cross-platform single-instance lock to prevent concurrent runs on one PC."""

from __future__ import annotations

import os
from pathlib import Path
from typing import IO

from .i18n import t


class InstanceAlreadyRunningError(RuntimeError):
    """Another shizuku-wizard run process already holds the lock."""


class SingleInstanceLock:
    """OS-enforced non-blocking file lock that releases automatically on exit."""

    def __init__(self, lock_path: Path) -> None:
        self.lock_path = lock_path
        self._fh: IO[str] | None = None

    def acquire(self) -> None:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = self.lock_path.open("a+", encoding="utf-8")
        try:
            self._lock_file(fh)
        except OSError as exc:
            existing_pid = self._read_pid(fh)
            fh.close()
            pid_hint = t("device.lock_pid_hint", pid=existing_pid) if existing_pid else ""
            raise InstanceAlreadyRunningError(t("device.err_already_running", pid_hint=pid_hint)) from exc
        fh.seek(0)
        fh.truncate()
        fh.write(f"{os.getpid()}\n")
        fh.flush()
        self._fh = fh

    def release(self) -> None:
        fh = self._fh
        self._fh = None
        if fh is None:
            return
        try:
            self._unlock_file(fh)
        except OSError:
            pass
        finally:
            try:
                fh.close()
            except OSError:
                pass

    def __enter__(self) -> SingleInstanceLock:
        self.acquire()
        return self

    def __exit__(self, _exc_type: object, _exc: object, _tb: object) -> None:
        self.release()

    @staticmethod
    def _read_pid(fh: IO[str]) -> str:
        try:
            fh.seek(0)
            return fh.read(32).strip()
        except OSError:
            return ""

    @staticmethod
    def _lock_file(fh: IO[str]) -> None:
        fh.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    @staticmethod
    def _unlock_file(fh: IO[str]) -> None:
        fh.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
