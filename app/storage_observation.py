"""Authenticate anonymous scan observations for conservative offline comparison."""

import hashlib
import hmac
import json
import os
import re
import secrets
import stat

MAX_FILE = 5 * 1024 * 1024
MAX_CANDIDATES = 50000
MIN_INTERVAL = 86400
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_FIELDS = {
    "version",
    "scope",
    "scan_started",
    "scan_finished",
    "minimum_age_seconds",
    "fingerprints",
    "signature",
}


def exclusive_write(path, data):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(data)


def create_key(path):
    exclusive_write(path, secrets.token_bytes(32))


def read_key(path):
    if os.path.islink(path):
        raise ValueError("Key may not be a symlink")
    descriptor = os.open(
        path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    )
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or (os.name != "nt" and info.st_mode & 0o077):
            raise ValueError("Key permissions are not private")
        key = stream.read(4097)
    if not 32 <= len(key) <= 4096:
        raise ValueError("Invalid key size")
    return key


def digest(key, data):
    return hmac.new(key, data, hashlib.sha256).hexdigest()


def scope_id(key, source, user, database, storage):
    fields = json.dumps([source, user, database, storage], separators=(",", ":"), ensure_ascii=True)
    return digest(key, b"knowly-storage-scope-v1\0" + fields.encode())


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def make_snapshot(key, scope, report, fingerprints):
    if not report.get("snapshot_eligible") or fingerprints is None:
        raise ValueError("An incomplete scan cannot be saved")
    body = {
        "version": 1,
        "scope": scope,
        "scan_started": report["scan_started"],
        "scan_finished": report["scan_finished"],
        "minimum_age_seconds": report["minimum_age_seconds"],
        "fingerprints": fingerprints,
    }
    body["signature"] = digest(key, b"knowly-storage-snapshot-v1\0" + canonical(body))
    validate_snapshot(key, body)
    return body


def validate_snapshot(key, snapshot):
    if not isinstance(snapshot, dict) or set(snapshot) != _FIELDS or snapshot["version"] != 1:
        raise ValueError("Invalid observation")
    if (
        type(snapshot["version"]) is not int
        or not isinstance(snapshot["scope"], str)
        or not _HEX.fullmatch(snapshot["scope"])
    ):
        raise ValueError("Invalid observation")
    started, finished, minimum = (
        snapshot[name] for name in ("scan_started", "scan_finished", "minimum_age_seconds")
    )
    if (
        any(type(value) is not int for value in (started, finished, minimum))
        or not 0 <= started <= finished
        or minimum < MIN_INTERVAL
    ):
        raise ValueError("Invalid observation")
    fingerprints = snapshot["fingerprints"]
    if not isinstance(fingerprints, list) or len(fingerprints) > MAX_CANDIDATES:
        raise ValueError("Invalid observation")
    if any(
        not isinstance(item, str) or not _HEX.fullmatch(item) for item in fingerprints
    ) or fingerprints != sorted(set(fingerprints)):
        raise ValueError("Invalid observation")
    signature = snapshot["signature"]
    unsigned = {key: value for key, value in snapshot.items() if key != "signature"}
    expected = digest(key, b"knowly-storage-snapshot-v1\0" + canonical(unsigned))
    if not isinstance(signature, str) or not hmac.compare_digest(signature, expected):
        raise ValueError("Invalid observation signature")
    return snapshot


def read_snapshot(key, path):
    if os.path.islink(path):
        raise ValueError("Observation may not be a symlink")
    descriptor = os.open(
        path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    )
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Invalid observation file")
        raw = stream.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        raise ValueError("Observation exceeds limit")
    return validate_snapshot(key, json.loads(raw))


def compare(key, first, second):
    validate_snapshot(key, first)
    validate_snapshot(key, second)
    if (
        first["scope"] != second["scope"]
        or first["minimum_age_seconds"] != second["minimum_age_seconds"]
    ):
        raise ValueError("Observations have different scope or age bounds")
    if second["scan_started"] - first["scan_finished"] < MIN_INTERVAL:
        raise ValueError("Observations are too close or out of order")
    shared = len(set(first["fingerprints"]) & set(second["fingerprints"]))
    return {
        "mode": "offline_observation_comparison",
        "same_potential_unreferenced": shared,
        "first_count": len(first["fingerprints"]),
        "second_count": len(second["fingerprints"]),
        "interval_seconds": second["scan_started"] - first["scan_finished"],
        "warning": "Repeated observations are not proof that deletion is safe.",
    }
