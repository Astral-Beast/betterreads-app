"""Bulk storage that may be slow or missing, such as a folder on a NAS.

Holds full-size covers and backups. Nothing here is needed to run: when the
archive is offline, covers are fetched again and backups wait.
"""

from __future__ import annotations

import logging
import os
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as TooSlow
from datetime import date
from pathlib import Path

log = logging.getLogger("betterreads")

# When a NAS isn't mounted, its folder can still exist, empty, on the server's
# own disk. The archive is only used if someone has put this file in it.
MARKER = ".betterreads"
PATIENCE = 3
RETRY_AFTER = 60
KEEP_BACKUPS = 14


class Archive:
    def __init__(self, root: Path | None):
        self.root = root
        self._offline_until = 0.0
        # A share that drops out can block a read for minutes, so reads happen
        # on these threads and pages stop waiting for them.
        self._pool = ThreadPoolExecutor(4, thread_name_prefix="archive")

    def _try[T](self, work: Callable[[Path], T]) -> T | None:
        root = self.root
        if root is None or time.monotonic() < self._offline_until:
            return None

        def checked() -> T:
            (root / MARKER).stat()
            return work(root)

        try:
            return self._pool.submit(checked).result(PATIENCE)
        except (OSError, TooSlow) as error:
            self._offline_until = time.monotonic() + RETRY_AFTER
            log.warning("The archive is offline (%s)", type(error).__name__)
            return None

    @property
    def online(self) -> bool:
        return self._try(lambda root: True) is True

    def read(self, name: str) -> bytes | None:
        def work(root: Path) -> bytes | None:
            path = root / name
            return path.read_bytes() if path.exists() else None

        return self._try(work)

    def write(self, name: str, data: bytes) -> None:
        self._try(lambda root: write_whole(root / name, data))

    def back_up(self, database: Path, uploads: Path) -> Path | None:
        """Save today's copy of everything readers entered, once a day."""
        if not self.online:
            return None
        folder = self.root / "backups"
        target = folder / f"betterreads-{date.today().isoformat()}.zip"
        if target.exists():
            return None
        folder.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory() as scratch:
            copy, bundle = Path(scratch, "betterreads.db"), Path(scratch, "backup.zip")
            source, snapshot = sqlite3.connect(database), sqlite3.connect(copy)
            try:
                source.backup(snapshot)
            finally:
                source.close()
                snapshot.close()
            with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.write(copy, copy.name)
                for image in sorted(uploads.glob("*.jpg")):
                    try:
                        archive.write(image, f"uploads/{image.name}", zipfile.ZIP_STORED)
                    except FileNotFoundError:
                        pass  # Replaced by its reader a moment ago.
            partial = target.with_suffix(".partial")
            shutil.copyfile(bundle, partial)
            os.replace(partial, target)
        for old in sorted(folder.glob("betterreads-????-??-??.zip"))[:-KEEP_BACKUPS]:
            old.unlink()
        return target


def write_whole(path: Path, data: bytes) -> None:
    """Write a file so that nobody ever sees half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.{secrets.token_hex(4)}.partial")
    partial.write_bytes(data)
    os.replace(partial, path)


def keep_backing_up(archive: Archive, database: Path, uploads: Path) -> threading.Event:
    """Check every hour whether today's backup is due. Set the event to stop."""
    stop = threading.Event()

    def loop() -> None:
        while True:
            try:
                if saved := archive.back_up(database, uploads):
                    log.warning("Backed up to %s", saved.name)
            except (OSError, sqlite3.Error):
                log.exception("The backup failed and will be tried again in an hour")
            if stop.wait(3600):
                return

    if archive.root is not None:
        threading.Thread(target=loop, name="backups", daemon=True).start()
    return stop
