"""Durable, single-deployment journal; local protected directory only."""

import json
import os
import sqlite3
import stat
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from journal_contract import Entry, JournalHold, advance


class JournalStore:
    """Append-only transitions with SQLite transactions and stale-state rejection.

    Caller must supply an existing trusted private directory and hold the future
    deployment lock across Docker operations. This store never executes Docker.
    A journal is never reused for a new deployment.
    """

    def __init__(self, path):
        self.path = Path(path).absolute()
        parent = self.path.parent
        info = parent.lstat()
        if (parent.resolve() != parent or not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.geteuid() or info.st_mode & 0o077):
            raise JournalHold("UNPROTECTED_JOURNAL_DIRECTORY")

    def _connect(self, mode):
        info = self.path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise JournalHold("UNPROTECTED_JOURNAL_FILE")
        conn = sqlite3.connect(self.path.as_uri() + "?mode=" + mode, uri=True,
                               isolation_level=None, timeout=5)
        try:
            if conn.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                raise JournalHold("UNEXPECTED_JOURNAL_MODE")
            if mode == "rw":
                conn.execute("PRAGMA synchronous=FULL")
            return conn
        except BaseException:
            conn.close()
            raise

    @staticmethod
    def _insert(conn, entry):
        conn.execute("INSERT INTO events(sequence, payload) VALUES (?, ?)",
                     (entry.sequence, json.dumps(asdict(entry), sort_keys=True)))

    @staticmethod
    def _load(conn):
        rows = conn.execute("SELECT sequence, payload FROM events ORDER BY sequence LIMIT 65").fetchall()
        if not rows or len(rows) > 64:
            raise JournalHold("JOURNAL_HISTORY_INVALID")
        prior = None
        for sequence, payload in rows:
            entry = Entry(**json.loads(payload))
            if sequence != entry.sequence:
                raise JournalHold("JOURNAL_SEQUENCE_MISMATCH")
            if prior is None:
                if (entry.phase != "PREPARED" or entry.sequence != 0
                        or entry.new_reader is not None or entry.new_auth is not None):
                    raise JournalHold("JOURNAL_INITIAL_STATE_INVALID")
            else:
                staged = (entry.new_reader, entry.new_auth) if entry.phase == "STAGED" else None
                if advance(prior, entry.phase, staged_ids=staged) != entry:
                    raise JournalHold("JOURNAL_HISTORY_INVALID")
            prior = entry
        return prior

    def initialize(self, entry):
        if (entry.phase != "PREPARED" or entry.sequence != 0
                or entry.new_reader is not None or entry.new_auth is not None):
            raise JournalHold("JOURNAL_INITIAL_STATE_INVALID")
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        # A failed initialization leaves a file; never silently replace it.
        with closing(self._connect("rw")) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("CREATE TABLE events (sequence INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
            self._insert(conn, entry)
            conn.commit()
        fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return entry

    def read(self):
        with closing(self._connect("ro")) as conn:
            return self._load(conn)

    def append(self, expected, target, *, staged_ids=None):
        with closing(self._connect("rw")) as conn:
            conn.execute("BEGIN IMMEDIATE")
            actual = self._load(conn)
            if actual != expected:
                raise JournalHold("STALE_JOURNAL_STATE")
            if actual.sequence >= 63:
                raise JournalHold("JOURNAL_HISTORY_LIMIT")
            updated = advance(actual, target, staged_ids=staged_ids)
            self._insert(conn, updated)
            conn.commit()
            return updated
