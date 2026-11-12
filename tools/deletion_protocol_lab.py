"""Synthetic deletion-record protocol; never authorize production restores with it."""

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from tools.deletion_journal_lab import MAX_EVENTS, _event


@contextmanager
def _single_writer(path):
    # Lab-only local POSIX lock: it is not a distributed lease or a fencing token.
    try:
        import fcntl
    except ImportError:
        raise RuntimeError("The laboratory protocol requires POSIX file locks") from None
    if not hasattr(os, "O_NOFOLLOW"):
        raise RuntimeError("The laboratory protocol requires O_NOFOLLOW")
    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BlockingIOError("Another laboratory writer is active") from None
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


class Protocol:
    def __init__(self, path, key, journal, checkpoint, witness):
        self.path = Path(path)
        self.fernet = Fernet(key)
        self.journal, self.checkpoint, self.witness = journal, checkpoint, witness

    def initialize(self):
        with self.path.open("xb"):
            pass
        self.path.chmod(0o600)
        with closing(sqlite3.connect(self.path)) as c, c:
            c.execute(
                "CREATE TABLE intent(id INTEGER PRIMARY KEY CHECK(id=1), ciphertext BLOB NOT NULL)"
            )

    def _separate(self):
        paths = [self.path, self.journal.path, self.checkpoint.path, self.witness.path]
        if any(os.path.samefile(paths[i], paths[j]) for i in range(4) for j in range(i)):
            raise ValueError("Each laboratory store must be a separate file")

    def _load(self):
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as c:
            rows = c.execute("SELECT ciphertext FROM intent").fetchall()
        if not rows:
            return None
        if len(rows) != 1:
            raise ValueError("Invalid intent")
        try:
            data = json.loads(self.fernet.decrypt(rows[0][0]))
            if not isinstance(data, dict) or set(data) != {"event", "previous"}:
                raise ValueError()
            event = _event(data["event"])
            previous = data["previous"]
            if (
                not isinstance(previous, list)
                or len(previous) != 2
                or type(previous[0]) is not int
                or not 0 <= previous[0] < MAX_EVENTS
                or not isinstance(previous[1], str)
                or len(previous[1]) != 64
                or any(ch not in "0123456789abcdef" for ch in previous[1])
            ):
                raise ValueError()
            return event, tuple(previous)
        except (InvalidToken, TypeError, ValueError, KeyError):
            raise ValueError("Intent cannot be verified") from None

    def _prepare(self, event, previous):
        data = json.dumps(
            {"event": event, "previous": previous}, sort_keys=True, separators=(",", ":")
        ).encode()
        encrypted = self.fernet.encrypt(data)
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=rw", uri=True)) as c, c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("SELECT 1 FROM intent").fetchone():
                raise ValueError("Another intent is pending")
            c.execute("INSERT INTO intent VALUES(1,?)", (encrypted,))

    def _candidate(self, event, previous):
        with closing(
            sqlite3.connect(self.journal.path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as c:
            count = c.execute("SELECT count(*) FROM events").fetchone()[0]
            if count == previous[0]:
                return self.journal.append(event, previous)
            if count != previous[0] + 1:
                raise ValueError("Unexpected journal length")
            row = c.execute("SELECT previous,tag FROM events WHERE seq=?", (count,)).fetchone()
        if not row or row[0] != previous[1]:
            raise ValueError("Journal does not extend the trusted head")
        candidate = (count, row[1])
        events = self.journal.verify(candidate)
        if events[-1] != event:
            raise ValueError("Pending intent differs from journal")
        return candidate

    def record(self, event, fault=lambda stage: None):
        with _single_writer(self.path):
            return self._record(event, fault)

    def _record(self, event, fault):
        self._separate()
        event = dict(_event(event))
        pending = self._load()
        if pending is None:
            events = self.witness.verify(self.journal, self.checkpoint)
            head = self.checkpoint.read()
            for old in events:
                if old["event_id"] == event["event_id"]:
                    if old != event:
                        raise ValueError("Event ID reused")
                    return head
            self._prepare(event, head)
            pending = event, head
            fault("intent")
        if pending[0] != event:
            raise ValueError("Another intent is pending")
        previous = pending[1]
        current_checkpoint = self.checkpoint.read()
        current_witness = self.witness.anchor.read()
        # The authenticated intent binds this operation to the pre-write head.
        if current_witness != previous and current_witness != current_checkpoint:
            raise ValueError("Unexpected witness state")
        candidate = self._candidate(event, previous)
        fault("journal")
        if current_checkpoint == previous:
            self.checkpoint.advance(previous, candidate)
        elif current_checkpoint != candidate:
            raise ValueError("Unexpected checkpoint state")
        fault("checkpoint")
        if current_witness == previous:
            self.witness.accept(self.journal, self.checkpoint, previous, candidate)
        elif current_witness != candidate:
            raise ValueError("Unexpected witness state")
        self.witness.verify(self.journal, self.checkpoint)
        fault("witness")
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=rw", uri=True)) as c, c:
            c.execute("DELETE FROM intent WHERE id=1")
        fault("cleared")
        return candidate
