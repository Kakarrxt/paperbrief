"""Seen-paper store (each paper is delivered once) and a run lock."""

from __future__ import annotations

import os
import sqlite3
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


class RunLock:
    """A lock file; a lock older than max_age_hours is treated as stale (a crashed run)."""

    def __init__(self, path: Path, max_age_hours: float = 6):
        self.path = path
        self.max_age = max_age_hours * 3600

    def __enter__(self):
        if self.path.exists() and time.time() - self.path.stat().st_mtime >= self.max_age:
            self.path.unlink(missing_ok=True)
        try:
            # O_EXCL makes check-and-create one step, so two runs started together cannot both get the lock.
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise RuntimeError(f"another run holds {self.path} (delete it if no run is active)") from None
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        return self

    def __exit__(self, *exc):
        self.path.unlink(missing_ok=True)
