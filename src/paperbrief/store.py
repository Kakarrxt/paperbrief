"""Seen-paper store (each paper is delivered once) and a run lock."""

from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import time
from datetime import date
from pathlib import Path

from paperbrief.models import Paper


class Store:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS seen (key TEXT PRIMARY KEY, first_seen TEXT, title TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT)")

    def is_seen(self, paper: Paper) -> bool:
        marks = ",".join("?" * len(paper.keys))
        return self.db.execute(f"SELECT 1 FROM seen WHERE key IN ({marks}) LIMIT 1", paper.keys).fetchone() is not None

    def mark_seen(self, papers: list[Paper]) -> None:
        today = date.today().isoformat()
        self.db.executemany(
            "INSERT OR IGNORE INTO seen VALUES (?, ?, ?)", [(k, today, p.title) for p in papers for k in p.keys]
        )
        self.db.commit()

    def get(self, name: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE name = ?", (name,)).fetchone()
        return row[0] if row else None

    def set(self, name: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (name, value))
        self.db.commit()

    def count(self) -> int:
        return self.db.execute("SELECT COUNT(DISTINCT title) FROM seen").fetchone()[0]


# `paperbrief run`, `.../bin/paperbrief run` or `python -m paperbrief run`; not a path that merely contains the name.
PAPERBRIEF_CMD = re.compile(r"(?:^|[\s/])paperbrief(?:\s|$)")


def _runs_paperbrief(pid: int) -> bool | None:
    """True if `pid` is a live PaperBrief process, False if not, None if this cannot be checked (no `ps`)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    try:
        out = subprocess.run(
            ["ps", "-ww", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return None
    # After a crash and reboot the PID may belong to an unrelated process; that must not hold the lock.
    return bool(PAPERBRIEF_CMD.search(out.stdout))


class RunLock:
    """A lock file holding the owner's PID. A lock whose process is gone, or older than max_age_hours, is stale."""

    def __init__(self, path: Path, max_age_hours: float = 6):
        self.path = path
        self.max_age = max_age_hours * 3600

    def __enter__(self):
        if self.path.exists() and self._stale():
            self.path.unlink(missing_ok=True)
        try:
            # O_EXCL makes check-and-create one step, so two runs started together cannot both get the lock.
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise RuntimeError(f"another run holds {self.path} (delete it if no run is active)") from None
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        return self

    def _stale(self) -> bool:
        try:
            pid = int(self.path.read_text().strip() or 0)
        except (OSError, ValueError):
            pid = 0
        if pid and pid != os.getpid():
            running = _runs_paperbrief(pid)
            if running is not None:
                return not running
        return time.time() - self.path.stat().st_mtime >= self.max_age

    def __exit__(self, *exc):
        # Remove only our own lock, never one a later run took over.
        try:
            if self.path.read_text().strip() == str(os.getpid()):
                self.path.unlink()
        except OSError:
            pass
