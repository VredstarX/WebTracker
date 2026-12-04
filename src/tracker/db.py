"""SQLite storage: target state, latest snapshot per target, and the change log.

All SQL lives in this file. Times are stored as UTC ISO 8601 strings.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from tracker.kinds.base import Change, Snapshot

SCHEMA = """
CREATE TABLE IF NOT EXISTS target_state (
    target_id        TEXT PRIMARY KEY,
    status           TEXT NOT NULL DEFAULT 'new',   -- new | ok | error | login_needed
    last_checked_at  TEXT,
    last_success_at  TEXT,
    last_changed_at  TEXT,
    last_error       TEXT,
    error_count      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS snapshots (
    target_id      TEXT PRIMARY KEY,
    fetched_at     TEXT NOT NULL,
    content_hash   TEXT NOT NULL,
    text           TEXT NOT NULL,
    data           TEXT,
    etag           TEXT,
    last_modified  TEXT
);

-- id is the feed cursor: AUTOINCREMENT never reuses an id, so ids only grow.
CREATE TABLE IF NOT EXISTS changes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    target_id    TEXT NOT NULL,
    label        TEXT NOT NULL,
    url          TEXT NOT NULL,
    type         TEXT NOT NULL,
    detected_at  TEXT NOT NULL,
    summary      TEXT NOT NULL,
    diff         TEXT,
    before       TEXT,
    after        TEXT
);
CREATE INDEX IF NOT EXISTS changes_target ON changes(target_id, id);
"""


def utc_iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text: str | None) -> datetime | None:
    if not text:
        return None
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


@dataclass
class TargetState:
    target_id: str
    status: str = "new"
    last_checked_at: str | None = None
    last_success_at: str | None = None
    last_changed_at: str | None = None
    last_error: str | None = None
    error_count: int = 0


@dataclass
class StoredChange:
    id: int
    target_id: str
    label: str
    url: str
    type: str
    detected_at: str
    summary: str
    diff: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None


class Store:
    def __init__(self, path: str | Path) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=10000")
            self._conn.executescript(SCHEMA)

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        # BEGIN IMMEDIATE takes the write lock up front, so two processes (the
        # server and a CLI `check`) can't interleave and change ids stay in
        # commit order.
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def _read(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, args).fetchall()

    # -- target state ----------------------------------------------------

    def state(self, target_id: str) -> TargetState:
        rows = self._read("SELECT * FROM target_state WHERE target_id = ?", (target_id,))
        return TargetState(**dict(rows[0])) if rows else TargetState(target_id=target_id)

    def states(self) -> dict[str, TargetState]:
        return {r["target_id"]: TargetState(**dict(r)) for r in self._read("SELECT * FROM target_state")}

    def _save_state(self, conn: sqlite3.Connection, state: TargetState) -> None:
        conn.execute(
            """INSERT INTO target_state (target_id, status, last_checked_at, last_success_at,
                                         last_changed_at, last_error, error_count)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(target_id) DO UPDATE SET
                 status = excluded.status, last_checked_at = excluded.last_checked_at,
                 last_success_at = excluded.last_success_at, last_changed_at = excluded.last_changed_at,
                 last_error = excluded.last_error, error_count = excluded.error_count""",
            (state.target_id, state.status, state.last_checked_at, state.last_success_at,
             state.last_changed_at, state.last_error, state.error_count),
        )

    # -- snapshots -------------------------------------------------------

    def snapshot(self, target_id: str) -> Snapshot | None:
        rows = self._read("SELECT * FROM snapshots WHERE target_id = ?", (target_id,))
        if not rows:
            return None
        row = rows[0]
        return Snapshot(
            text=row["text"],
            data=json.loads(row["data"]) if row["data"] else None,
            etag=row["etag"],
            last_modified=row["last_modified"],
        )

    # -- one check's result, written atomically --------------------------

    def record(
        self,
        state: TargetState,
        *,
        snapshot: Snapshot | None = None,
        changes: list[Change] = (),
        label: str = "",
        url: str = "",
        now: datetime,
    ) -> list[int]:
        """Save a check: new state, optional new snapshot, and any changes. Returns change ids."""
        stamp = utc_iso(now)
        ids = []
        with self._write() as conn:
            self._save_state(conn, state)
            if snapshot is not None:
                conn.execute(
                    """INSERT INTO snapshots (target_id, fetched_at, content_hash, text, data, etag, last_modified)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(target_id) DO UPDATE SET
                         fetched_at = excluded.fetched_at, content_hash = excluded.content_hash,
                         text = excluded.text, data = excluded.data,
                         etag = excluded.etag, last_modified = excluded.last_modified""",
                    (state.target_id, stamp, snapshot.content_hash, snapshot.text,
                     json.dumps(snapshot.data) if snapshot.data is not None else None,
                     snapshot.etag, snapshot.last_modified),
                )
            for change in changes:
                cursor = conn.execute(
                    """INSERT INTO changes (target_id, label, url, type, detected_at, summary, diff, before, after)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (state.target_id, label, url, change.type, stamp, change.summary, change.diff,
                     json.dumps(change.before) if change.before is not None else None,
                     json.dumps(change.after) if change.after is not None else None),
                )
                ids.append(cursor.lastrowid)
        return ids

    # -- the change feed -------------------------------------------------

    def changes_after(self, after_id: int, limit: int) -> list[StoredChange]:
        rows = self._read("SELECT * FROM changes WHERE id > ? ORDER BY id LIMIT ?", (after_id, limit))
        return [self._change(r) for r in rows]

    def change(self, change_id: int) -> StoredChange | None:
        rows = self._read("SELECT * FROM changes WHERE id = ?", (change_id,))
        return self._change(rows[0]) if rows else None

    @staticmethod
    def _change(row: sqlite3.Row) -> StoredChange:
        values = dict(row)
        values["before"] = json.loads(values["before"]) if values["before"] else None
        values["after"] = json.loads(values["after"]) if values["after"] else None
        return StoredChange(**values)
