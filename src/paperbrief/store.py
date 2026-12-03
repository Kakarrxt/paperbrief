"""Run state: seen papers, per-feed checkpoints, papers held for later, the delivery outbox, and the run lock."""

from __future__ import annotations

import dataclasses
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from paperbrief.models import Paper

SCHEMA = """
CREATE TABLE IF NOT EXISTS seen (key TEXT PRIMARY KEY, first_seen TEXT, title TEXT);
CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS feed_state (
    name TEXT PRIMARY KEY, last_ok TEXT, fail_streak INTEGER NOT NULL DEFAULT 0, failing_since TEXT, last_error TEXT
);
CREATE TABLE IF NOT EXISTS pending (key TEXT PRIMARY KEY, paper TEXT, first_held TEXT, tries INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS outbox (id TEXT PRIMARY KEY, created TEXT, payload TEXT, todo TEXT, last_error TEXT);
"""
PENDING_DAYS, PENDING_TRIES = 14, 5
OUTBOX_DAYS = 3
_PAPER_FIELDS = {f.name for f in dataclasses.fields(Paper)}


def paper_to_json(p: Paper) -> str:
    return json.dumps(dataclasses.asdict(p), ensure_ascii=False)


def paper_from_json(raw: str) -> Paper:
    data = json.loads(raw)
    return Paper(**{k: v for k, v in data.items() if k in _PAPER_FIELDS})


class Store:
    """One SQLite file per config. Tables are created on open, so older files gain the new ones in place."""

    def __init__(self, path: Path):
        self.db = sqlite3.connect(path, timeout=30)
        self.db.executescript(SCHEMA)

    # ---------------------------------------------------------------- seen papers

    def is_seen(self, paper: Paper) -> bool:
        marks = ",".join("?" * len(paper.keys))
        return self.db.execute(f"SELECT 1 FROM seen WHERE key IN ({marks}) LIMIT 1", paper.keys).fetchone() is not None

    def _mark(self, papers: list[Paper]) -> None:
        today = date.today().isoformat()
        keys = [(k, today, p.title) for p in papers for k in p.keys]
        self.db.executemany("INSERT OR IGNORE INTO seen VALUES (?, ?, ?)", keys)
        self.db.executemany("DELETE FROM pending WHERE key = ?", [(k,) for k, _, _ in keys])

    def mark_seen(self, papers: list[Paper]) -> None:
        with self.db:
            self._mark(papers)

    def count(self) -> int:
        return self.db.execute("SELECT COUNT(DISTINCT title) FROM seen").fetchone()[0]

    def get(self, name: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE name = ?", (name,)).fetchone()
        return row[0] if row else None

    def set(self, name: str, value: str) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (name, value))

    # ---------------------------------------------------------------- feed checkpoints

    def feed_since(self, name: str) -> date | None:
        """The day of this feed's last successful fetch; None for a feed never fetched."""
        row = self.db.execute("SELECT last_ok FROM feed_state WHERE name = ?", (name,)).fetchone()
        if row:
            return date.fromisoformat(row[0]) if row[0] else None
        if self.db.execute("SELECT 1 FROM feed_state LIMIT 1").fetchone():
            return None  # a feed added since the last run
        # A state file from before per-feed checkpoints only knows the last successful run.
        last = self.get("last_success")
        return date.fromisoformat(last) if last else None

    def feed_streak(self, name: str) -> tuple[int, str | None]:
        row = self.db.execute("SELECT fail_streak, failing_since FROM feed_state WHERE name = ?", (name,)).fetchone()
        return (row[0], row[1]) if row else (0, None)

    def record_feeds(self, ok: list[str], failed: dict[str, str], keep: list[str]) -> None:
        today = date.today().isoformat()
        with self.db:
            for name in ok:
                self.db.execute(
                    "INSERT INTO feed_state (name, last_ok, fail_streak) VALUES (?, ?, 0) ON CONFLICT(name) DO UPDATE "
                    "SET last_ok = excluded.last_ok, fail_streak = 0, failing_since = NULL, last_error = NULL",
                    (name, today),
                )
            for name, error in failed.items():
                self.db.execute(
                    "INSERT INTO feed_state (name, fail_streak, failing_since, last_error) VALUES (?, 1, ?, ?) "
                    "ON CONFLICT(name) DO UPDATE SET fail_streak = fail_streak + 1, "
                    "failing_since = COALESCE(failing_since, excluded.failing_since), last_error = excluded.last_error",
                    (name, today, error),
                )
            marks = ",".join("?" * len(keep))
            self.db.execute(f"DELETE FROM feed_state WHERE name NOT IN ({marks})", keep)

    # ---------------------------------------------------------------- papers held for a later run

    def pending(self) -> tuple[list[Paper], int]:
        """Held papers still worth a try, and how many expired (older than PENDING_DAYS or tried PENDING_TRIES times)."""
        cutoff = (date.today() - timedelta(days=PENDING_DAYS)).isoformat()
        with self.db:
            expired = self.db.execute(
                "DELETE FROM pending WHERE first_held < ? OR tries >= ?", (cutoff, PENDING_TRIES)
            ).rowcount
        rows = self.db.execute("SELECT paper FROM pending ORDER BY first_held").fetchall()
        return [paper_from_json(r[0]) for r in rows], expired

    def hold(self, papers: list[Paper]) -> None:
        today = date.today().isoformat()
        with self.db:
            for p in papers:
                fresh = dataclasses.replace(p, score=0, reason="", brief={}, num=0, read_level="abstract only")
                self.db.execute(
                    "INSERT INTO pending VALUES (?, ?, ?, 1) "
                    "ON CONFLICT(key) DO UPDATE SET paper = excluded.paper, tries = tries + 1",
                    (p.keys[0], paper_to_json(fresh), today),
                )

    # ---------------------------------------------------------------- delivery outbox

    def outbox_add(self, payload: dict, channels: list[str], delivered: list[Paper]) -> str:
        """Save a rendered digest and mark its papers seen in one transaction: from here on, delivery is retried."""
        box = f"{datetime.now():%Y-%m-%d %H%M%S}-{uuid.uuid4().hex[:6]}"
        with self.db:
            self.db.execute(
                "INSERT INTO outbox VALUES (?, ?, ?, ?, NULL)",
                (box, date.today().isoformat(), json.dumps(payload, ensure_ascii=False), json.dumps(channels)),
            )
            self._mark(delivered)
        return box

    def outbox_done(self, box: str, channel: str) -> None:
        with self.db:
            row = self.db.execute("SELECT todo FROM outbox WHERE id = ?", (box,)).fetchone()
            if row is None:
                return
            todo = [c for c in json.loads(row[0]) if c != channel]
            if todo:
                self.db.execute("UPDATE outbox SET todo = ? WHERE id = ?", (json.dumps(todo), box))
            else:
                self.db.execute("DELETE FROM outbox WHERE id = ?", (box,))

    def outbox_failed(self, box: str, error: str) -> None:
        with self.db:
            self.db.execute("UPDATE outbox SET last_error = ? WHERE id = ?", (error, box))

    def outbox(self) -> tuple[list[tuple[str, dict, list[str]]], list[str]]:
        """Digests with channels still to send, and the ids of those dropped after OUTBOX_DAYS."""
        cutoff = (date.today() - timedelta(days=OUTBOX_DAYS)).isoformat()
        with self.db:
            old = [r[0] for r in self.db.execute("SELECT id FROM outbox WHERE created < ?", (cutoff,))]
            self.db.execute("DELETE FROM outbox WHERE created < ?", (cutoff,))
        rows = self.db.execute("SELECT id, payload, todo FROM outbox ORDER BY id").fetchall()
        return [(r[0], json.loads(r[1]), json.loads(r[2])) for r in rows], old


# `paperbrief run`, `.../bin/paperbrief run` or `python -m paperbrief run`; not a path that merely contains the name.
PAPERBRIEF_CMD = re.compile(r"(?:^|[\s/])paperbrief(?:\s|$)")


def _alive_windows(pid: int) -> bool:
    import ctypes

    kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    code = ctypes.c_ulong()
    ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
    kernel.CloseHandle(handle)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def _runs_paperbrief(pid: int) -> bool | None:
    """True if `pid` is a live PaperBrief process, False if not, None if this cannot be checked."""
    if sys.platform == "win32":
        # os.kill(pid, 0) on Windows sends CTRL_C_EVENT; it is not a liveness probe there.
        # Windows has no `ps`, so a live process of any name holds the lock until max_age_hours.
        return None if _alive_windows(pid) else False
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
            pid = int(self.path.read_text(encoding="utf-8").strip() or 0)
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
            if self.path.read_text(encoding="utf-8").strip() == str(os.getpid()):
                self.path.unlink()
        except OSError:
            pass
