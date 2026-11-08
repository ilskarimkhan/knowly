"""Synthetic journal experiment; not connected to production deletions or restore.

The caller must keep the expected head separately. This experiment does not
provide independent storage, key custody, replication, or deletion replay.
"""

import base64
import hashlib
import hmac
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken

ZERO = "0" * 64
KINDS = {"task", "document", "source", "account", "consent"}
MAX_EVENTS = 10000


def _event(value):
    basic = {"event_id", "user_id", "kind", "entity_id"}
    if not isinstance(value, dict) or set(value) not in (
        basic,
        basic | {"generation"},
        basic | {"generation", "original_generation"},
    ):
        raise ValueError("Invalid event")
    if value["kind"] not in KINDS:
        raise ValueError("Unsupported event")
    if "generation" in value and value["kind"] not in ("task", "document"):
        raise ValueError("Unsupported generation event")
    if ("original_generation" in value) != (value["kind"] == "document" and "generation" in value):
        raise ValueError("Document and original generations must be paired")
    names = ("event_id", "user_id", "entity_id")
    if "generation" in value:
        names += ("generation",)
    if "original_generation" in value:
        names += ("original_generation",)
    for name in names:
        if not isinstance(value[name], str) or str(UUID(value[name])) != value[name]:
            raise ValueError("Invalid identifier")
    return value


class Journal:
    def __init__(self, path, key):
        self.path = Path(path)
        self.fernet = Fernet(key)
        self.mac_key = hmac.digest(
            base64.urlsafe_b64decode(key), b"knowly-deletion-lab-v1", "sha256"
        )

    def initialize(self):
        # Exclusive creation keeps this experiment from replacing an existing DB.
        with self.path.open("xb"):
            pass
        self.path.chmod(0o600)
        with closing(sqlite3.connect(self.path)) as c, c:
            c.execute(
                "CREATE TABLE events(seq INTEGER PRIMARY KEY, event_id TEXT UNIQUE NOT NULL, ciphertext BLOB NOT NULL, previous TEXT NOT NULL, tag TEXT NOT NULL)"
            )

    def _read(self, connection, expected):
        if (
            not isinstance(expected, tuple)
            or len(expected) != 2
            or type(expected[0]) is not int
            or not 0 <= expected[0] <= MAX_EVENTS
            or not isinstance(expected[1], str)
            or len(expected[1]) != 64
        ):
            raise ValueError("Trusted checkpoint required")
        rows = connection.execute(
            "SELECT seq,event_id,ciphertext,previous,tag FROM events ORDER BY seq LIMIT ?",
            (MAX_EVENTS + 1,),
        ).fetchall()
        if len(rows) != expected[0]:
            raise ValueError("Journal length does not match trusted checkpoint")
        previous, events = ZERO, []
        for number, (seq, event_id, ciphertext, parent, tag) in enumerate(rows, 1):
            if seq != number or parent != previous or not isinstance(ciphertext, bytes):
                raise ValueError("Journal sequence invalid")
            raw = (
                str(seq).encode()
                + b"\0"
                + event_id.encode()
                + b"\0"
                + parent.encode()
                + b"\0"
                + ciphertext
            )
            actual = hmac.new(self.mac_key, raw, hashlib.sha256).hexdigest()
            if not hmac.compare_digest(actual, tag):
                raise ValueError("Journal integrity failure")
            try:
                value = _event(json.loads(self.fernet.decrypt(ciphertext)))
            except (InvalidToken, ValueError, TypeError):
                raise ValueError("Journal payload invalid") from None
            if value["event_id"] != event_id:
                raise ValueError("Journal identity mismatch")
            previous = actual
            events.append(value)
        if not hmac.compare_digest(previous, expected[1]):
            raise ValueError("Journal head mismatch")
        return events

    def verify(self, expected):
        # URI mode=ro prevents creation of an absent journal.
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as c:
            return self._read(c, expected)

    def append(self, event, expected):
        event = _event(event)
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=rw", uri=True)) as c, c:
            c.execute("BEGIN IMMEDIATE")
            events = self._read(c, expected)
            for old in events:
                if old["event_id"] == event["event_id"]:
                    if old != event:
                        raise ValueError("Event ID reused")
                    return expected
            if len(events) == MAX_EVENTS:
                raise ValueError("Journal capacity reached")
            seq = len(events) + 1
            ciphertext = self.fernet.encrypt(
                json.dumps(event, sort_keys=True, separators=(",", ":")).encode()
            )
            raw = (
                str(seq).encode()
                + b"\0"
                + event["event_id"].encode()
                + b"\0"
                + expected[1].encode()
                + b"\0"
                + ciphertext
            )
            tag = hmac.new(self.mac_key, raw, hashlib.sha256).hexdigest()
            c.execute(
                "INSERT INTO events VALUES(?,?,?,?,?)",
                (seq, event["event_id"], ciphertext, expected[1], tag),
            )
            c.commit()
            return seq, tag
