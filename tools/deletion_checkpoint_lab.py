"""Isolated checkpoint experiment; it is not a production trust anchor."""

import hashlib
import hmac
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import UUID

from tools.deletion_journal_lab import ZERO


class Checkpoint:
    def __init__(self, path, key, journal_id):
        self.path = Path(path)
        if not isinstance(key, bytes) or len(key) < 32:
            raise ValueError("Checkpoint key must contain at least 32 bytes")
        if str(UUID(journal_id)) != journal_id:
            raise ValueError("Invalid journal ID")
        self.key = key
        self.journal_id = journal_id

    def _tag(self, seq, digest):
        message = f"knowly-checkpoint-lab-v1\0{self.journal_id}\0{seq}\0{digest}".encode()
        return hmac.new(self.key, message, hashlib.sha256).hexdigest()

    def initialize(self):
        with self.path.open("xb"):
            pass
        self.path.chmod(0o600)
        with closing(sqlite3.connect(self.path)) as c, c:
            c.execute(
                "CREATE TABLE checkpoint(id INTEGER PRIMARY KEY CHECK(id=1), seq INTEGER NOT NULL, digest TEXT NOT NULL, tag TEXT NOT NULL)"
            )
            c.execute("INSERT INTO checkpoint VALUES(1,?,?,?)", (0, ZERO, self._tag(0, ZERO)))

    def _current(self, c):
        rows = c.execute("SELECT seq,digest,tag FROM checkpoint").fetchall()
        if len(rows) != 1:
            raise ValueError("Checkpoint missing or invalid")
        seq, digest, tag = rows[0]
        if (
            type(seq) is not int
            or seq < 0
            or not isinstance(digest, str)
            or len(digest) != 64
            or not isinstance(tag, str)
        ):
            raise ValueError("Checkpoint invalid")
        try:
            valid = hmac.compare_digest(self._tag(seq, digest), tag)
        except (UnicodeError, TypeError):
            valid = False
        if not valid:
            raise ValueError("Checkpoint integrity failure")
        return seq, digest

    def read(self):
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as c:
            return self._current(c)

    def advance(self, previous, new):
        if (
            not isinstance(previous, tuple)
            or not isinstance(new, tuple)
            or len(previous) != 2
            or len(new) != 2
            or type(new[0]) is not int
            or type(previous[0]) is not int
            or new[0] != previous[0] + 1
            or not isinstance(new[1], str)
            or len(new[1]) != 64
            or any(ch not in "0123456789abcdef" for ch in new[1])
        ):
            raise ValueError("Invalid checkpoint transition")
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=rw", uri=True)) as c, c:
            c.execute("BEGIN IMMEDIATE")
            if self._current(c) != previous:
                raise ValueError("Stale checkpoint")
            c.execute(
                "UPDATE checkpoint SET seq=?,digest=?,tag=? WHERE id=1",
                (new[0], new[1], self._tag(*new)),
            )
        return new
