"""Run state: seen papers, per-feed checkpoints, papers held for later, the delivery outbox, and the run lock."""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import sqlite3
import sys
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
CREATE TABLE IF NOT EXISTS outbox (
    id TEXT PRIMARY KEY, created TEXT, config TEXT, payload TEXT, todo TEXT, dest TEXT, parts TEXT, keys TEXT,
    last_error TEXT
);
"""
PENDING_DAYS, PENDING_TRIES = 14, 5
OUTBOX_DAYS = 10  # longer than a week, so a weekly schedule gets at least one retry
_PAPER_FIELDS = {f.name for f in dataclasses.fields(Paper)}


@dataclasses.dataclass
class Queued:
    """A digest in the outbox: what to send, the channels still to do, where each was meant to go."""

    id: str
    payload: dict
    todo: list[str]
    dest: dict[str, str]
    parts: dict[str, int]


def paper_to_json(p: Paper) -> str:
    return json.dumps(dataclasses.asdict(p), ensure_ascii=False)


def paper_from_json(raw: str) -> Paper:
    data = json.loads(raw)
    return Paper(**{k: v for k, v in data.items() if k in _PAPER_FIELDS})


class Store:
    """One SQLite file per config. Tables are created on open, so older files gain the new ones in place."""

    def __init__(self, path: Path, config_id: str = ""):
        self.db = sqlite3.connect(path, timeout=30)
        cols = [r[1] for r in self.db.execute("PRAGMA table_info(outbox)")]
        if cols and "keys" not in cols:
            # An outbox from an unreleased development build: keep it aside instead of failing to open.
            with self.db:
                self.db.execute("ALTER TABLE outbox RENAME TO outbox_dev_old")
        self.db.executescript(SCHEMA)
        self.config_id = config_id

    # ---------------------------------------------------------------- seen papers

    def is_seen(self, paper: Paper) -> bool:
        keys = paper.keys + paper.legacy_keys
        marks = ",".join("?" * len(keys))
        return self.db.execute(f"SELECT 1 FROM seen WHERE key IN ({marks}) LIMIT 1", keys).fetchone() is not None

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

    def feed_failing_since(self, name: str) -> date | None:
        row = self.db.execute("SELECT failing_since FROM feed_state WHERE name = ?", (name,)).fetchone()
        return date.fromisoformat(row[0]) if row and row[0] else None

    def feed_streak(self, name: str) -> tuple[int, str | None]:
        row = self.db.execute("SELECT fail_streak, failing_since FROM feed_state WHERE name = ?", (name,)).fetchone()
        return (row[0], row[1]) if row else (0, None)

    def record_feeds(self, ok: list[str], failed: dict[str, str], keep: list[str]) -> None:
        today = date.today().isoformat()
        with self.db:
            last = self.get("last_success")
            if last and not self.db.execute("SELECT 1 FROM feed_state LIMIT 1").fetchone():
                # First run after an upgrade: every feed starts from the old run-wide date, so a feed that
                # fails on this run still catches up from there later.
                self.db.executemany(
                    "INSERT OR IGNORE INTO feed_state (name, last_ok) VALUES (?, ?)", [(n, last) for n in keep]
                )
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

    def pending(self, peek: bool = False) -> tuple[list[Paper], int]:
        """Held papers still worth a try, and how many expired (older than PENDING_DAYS or tried PENDING_TRIES times).

        peek=True (a preview) reads without dropping the expired ones.
        """
        cutoff = (date.today() - timedelta(days=PENDING_DAYS)).isoformat()
        live = "first_held >= ? AND tries < ?"
        if peek:
            expired = self.db.execute(
                f"SELECT COUNT(*) FROM pending WHERE NOT ({live})", (cutoff, PENDING_TRIES)
            ).fetchone()[0]
        else:
            with self.db:
                expired = self.db.execute(f"DELETE FROM pending WHERE NOT ({live})", (cutoff, PENDING_TRIES)).rowcount
        rows = self.db.execute(
            f"SELECT paper FROM pending WHERE {live} ORDER BY first_held", (cutoff, PENDING_TRIES)
        ).fetchall()
        return [paper_from_json(r[0]) for r in rows], expired

    def hold(self, papers: list[Paper], count: bool = True) -> None:
        """Keep papers for a later run. count=False keeps them without using up one of their PENDING_TRIES
        (papers chosen for this run's digest, held only until the outbox entry marks them seen)."""
        today = date.today().isoformat()
        with self.db:
            for p in papers:
                fresh = dataclasses.replace(p, score=0, reason="", brief={}, num=0, read_level="abstract only")
                self.db.execute(
                    "INSERT INTO pending VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET paper = excluded.paper, tries = tries + excluded.tries",
                    (p.keys[0], paper_to_json(fresh), today, 1 if count else 0),
                )

    # ---------------------------------------------------------------- delivery outbox

    def outbox_add(self, payload: dict, dest: dict[str, str], delivered: list[Paper]) -> str | None:
        """Save a rendered digest and mark its papers seen in one transaction: from here on, delivery is retried.

        dest maps each external channel to a fingerprint of where it goes. With no external channel, nothing is
        queued and the papers are just marked seen.
        """
        with self.db:
            self._mark(delivered)
            if not dest:
                return None
            box = f"{datetime.now():%Y-%m-%d %H%M%S}-{uuid.uuid4().hex[:6]}"
            keys = [k for p in delivered for k in p.keys]
            self.db.execute(
                "INSERT INTO outbox VALUES (?, ?, ?, ?, ?, ?, '{}', ?, NULL)",
                (
                    box,
                    date.today().isoformat(),
                    self.config_id,
                    json.dumps(payload, ensure_ascii=False),
                    json.dumps(list(dest)),
                    json.dumps(dest),
                    json.dumps(keys),
                ),
            )
        return box

    def _row(self, box: str, col: str):
        row = self.db.execute(f"SELECT {col} FROM outbox WHERE id = ?", (box,)).fetchone()
        return json.loads(row[0]) if row else None

    def outbox_done(self, box: str, channel: str) -> None:
        with self.db:
            todo = self._row(box, "todo")
            if todo is None:
                return
            todo = [c for c in todo if c != channel]
            if todo:
                self.db.execute("UPDATE outbox SET todo = ? WHERE id = ?", (json.dumps(todo), box))
            else:
                self.db.execute("DELETE FROM outbox WHERE id = ?", (box,))

    def outbox_part(self, box: str, channel: str, sent: int) -> None:
        """Record how many parts of a split chat message went out, so a retry resumes after them."""
        with self.db:
            parts = self._row(box, "parts")
            if parts is None:
                return
            parts[channel] = sent
            self.db.execute("UPDATE outbox SET parts = ? WHERE id = ?", (json.dumps(parts), box))

    def outbox_payload(self, box: str, payload: dict) -> None:
        with self.db:
            self.db.execute(
                "UPDATE outbox SET payload = ? WHERE id = ?", (json.dumps(payload, ensure_ascii=False), box)
            )

    def outbox_failed(self, box: str, error: str) -> None:
        with self.db:
            self.db.execute("UPDATE outbox SET last_error = ? WHERE id = ?", (error, box))

    def has_outbox(self) -> bool:
        return (
            self.db.execute("SELECT 1 FROM outbox WHERE config = ? LIMIT 1", (self.config_id,)).fetchone() is not None
        )

    def outbox_drop(self, box: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM outbox WHERE id = ?", (box,))

    def outbox_dest(self, box: str, channel: str, fp: str) -> None:
        """Bind a channel that had no known destination to the one it is now sent to."""
        with self.db:
            dest = self._row(box, "dest")
            if dest is not None:
                dest[channel] = fp
                self.db.execute("UPDATE outbox SET dest = ? WHERE id = ?", (json.dumps(dest), box))

    def outbox(self) -> tuple[list[Queued], list[Queued]]:
        """This config's digests with channels still to send, and those older than OUTBOX_DAYS (still stored).

        Rows of other configs that share the folder are left alone. The caller saves an expired digest as a file
        and only then removes it with outbox_drop. Its papers stay seen: some channels may have had it.
        """
        cutoff = (date.today() - timedelta(days=OUTBOX_DAYS)).isoformat()
        cols = "id, payload, todo, dest, parts"

        def rows(cond: str) -> list[Queued]:
            found = self.db.execute(
                f"SELECT {cols} FROM outbox WHERE config = ? AND {cond} ORDER BY id", (self.config_id, cutoff)
            ).fetchall()
            return [Queued(r[0], json.loads(r[1]), json.loads(r[2]), json.loads(r[3]), json.loads(r[4])) for r in found]

        return rows("created >= ?"), rows("created < ?")


def _lock(f) -> None:
    if sys.platform == "win32":
        import msvcrt

        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(f) -> None:
    if sys.platform == "win32":
        import msvcrt

        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


class RunLock:
    """An OS file lock (flock, or msvcrt on Windows). The OS releases it when the process ends, even after a crash,
    so a lock can never go stale and two runs can never both hold it. The file stays; it holds the last owner's PID."""

    def __init__(self, path: Path):
        self.path = path
        self.f = None

    def __enter__(self):
        f = open(self.path, "a+", encoding="utf-8")  # noqa: SIM115 (held open while the lock is held)
        try:
            _lock(f)
        except (BlockingIOError, PermissionError):
            f.close()
            raise RuntimeError(f"another run holds {self.path}; it is released when that run ends") from None
        except OSError as exc:
            f.close()
            raise RuntimeError(f"could not lock {self.path}: {exc}") from None
        f.seek(0)
        f.truncate()
        f.write(str(os.getpid()))
        f.flush()
        self.f = f
        return self

    def __exit__(self, *exc):
        if self.f is not None:
            with contextlib.suppress(OSError):
                _unlock(self.f)
            self.f.close()
            self.f = None
