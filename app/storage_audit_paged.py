"""Bounded streaming observations. Results never authorize removal."""

import hashlib
import hmac
import math
import os
import stat
import time
from collections import Counter
from pathlib import Path

from app.storage_audit import canonical_uuid, parse_path, references, timestamp
from app.storage_observation import MAX_CANDIDATES


class ScanState:
    def __init__(self):
        self.complete = True
        self.anomalies = 0
        self.inspected = 0
        self.pages = 0


def iter_local(root, user, maximum, state):
    root = Path(root)
    account = root / user
    if root.is_symlink() or not root.is_dir() or account.is_symlink():
        raise ValueError("Invalid storage directory")
    if not account.exists():
        return
    if not account.is_dir():
        raise ValueError("Invalid account directory")

    def entries(directory):
        with os.scandir(directory) as stream:
            for entry in stream:
                state.inspected += 1
                if state.inspected > maximum:
                    state.complete = False
                    return
                yield entry

    for folder in entries(account):
        try:
            canonical_uuid(folder.name)
            if not folder.is_dir(follow_symlinks=False):
                raise ValueError("Invalid directory")
        except (OSError, ValueError):
            state.complete, state.anomalies = False, state.anomalies + 1
            continue
        try:
            for entry in entries(folder.path):
                try:
                    info = entry.stat(follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode):
                        raise ValueError("Invalid object")
                    yield f"{user}/{folder.name}/{entry.name}", max(info.st_mtime, info.st_ctime)
                except (OSError, ValueError):
                    state.complete, state.anomalies = False, state.anomalies + 1
            if state.inspected > maximum:
                return
        except OSError:
            state.complete, state.anomalies = False, state.anomalies + 1


def iter_supabase(c, user, maximum, page_size, state):
    if not c.postgres:
        raise ValueError("Supabase metadata requires PostgreSQL")
    cursor = ""
    while True:
        remaining = maximum - state.inspected
        size = min(page_size, remaining + 1)
        rows = c.execute(
            "SELECT name,created_at,updated_at FROM storage.objects "
            "WHERE bucket_id=? AND name LIKE ? AND name>? ORDER BY name LIMIT ?",
            ("knowly-private", user + "/%", cursor, size),
        ).fetchall()
        state.pages += 1
        if len(rows) > size:
            raise ValueError("Invalid storage page")
        for row in rows:
            if state.inspected >= maximum:
                state.complete = False
                return
            name = row["name"]
            if not isinstance(name, str) or not name.startswith(user + "/") or name <= cursor:
                state.complete, state.anomalies = False, state.anomalies + 1
                return
            cursor = name
            state.inspected += 1
            try:
                when = max(timestamp(row["created_at"]), timestamp(row["updated_at"]))
            except (ValueError, TypeError, OverflowError):
                when = None
            yield name, when
        if len(rows) < size:
            return


def fingerprint(key, path, modified):
    data = b"knowly-storage-object-v1\0" + path.encode() + b"\0" + float(modified).hex().encode()
    return hmac.new(key, data, hashlib.sha256).hexdigest()


def audit_paged(
    c,
    user,
    source,
    *,
    root=None,
    reference_limit=10000,
    max_entries=100000,
    page_size=500,
    min_age=86400,
    include_paths=False,
    key=None,
    now=None,
):
    user = canonical_uuid(user)
    if not 1 <= reference_limit <= 50000 or not 1 <= max_entries <= 1000000:
        raise ValueError("Invalid inventory bounds")
    if not 1 <= page_size <= 1000 or min_age < 86400:
        raise ValueError("Invalid inventory bounds")
    started = time.time() if now is None else now
    active, pending, refs_complete, errors = references(c, user, reference_limit)
    state = ScanState()
    if source == "local":
        items = iter_local(root, user, max_entries, state)
    elif source == "supabase":
        items = iter_supabase(c, user, max_entries, page_size, state)
    else:
        raise ValueError("Invalid source")
    counts = Counter()
    seen_active, observations, candidates = set(), [], set()
    paths_truncated = candidate_overflow = False
    for path, modified in items:
        try:
            _, _, generation = parse_path(path, user)
        except (ValueError, TypeError, AttributeError):
            counts["unrecognized"] += 1
            state.complete = False
            continue
        if path in active:
            label = "active"
            seen_active.add(path)
        elif path in pending:
            label = "pending_cleanup"
        elif generation is None:
            label = "legacy_unverified"
        elif modified is None or modified > started - min_age:
            label = "recent_or_unknown_age"
        elif not refs_complete:
            label = "indeterminate"
        else:
            label = "potential_unreferenced"
            if key is not None:
                if len(candidates) < MAX_CANDIDATES:
                    candidates.add(fingerprint(key, path, modified))
                else:
                    candidate_overflow = True
        counts[label] += 1
        if include_paths and label not in ("active", "pending_cleanup"):
            if len(observations) < 1000:
                observations.append({"path": path, "observation": label})
            else:
                paths_truncated = True
    complete = refs_complete and state.complete and state.anomalies == 0
    if not complete:
        counts["indeterminate"] += counts["potential_unreferenced"]
        counts["potential_unreferenced"] = 0
        for observation in observations:
            if observation["observation"] == "potential_unreferenced":
                observation["observation"] = "indeterminate"
        candidates.clear()
    finished = time.time() if now is None else now
    snapshot_reasons = []
    if key is None:
        snapshot_reasons.append("comparison_key_not_provided")
    if not complete:
        snapshot_reasons.append("incomplete_scan")
    if candidate_overflow:
        snapshot_reasons.append("candidate_limit_exceeded")
    if finished < started:
        snapshot_reasons.append("clock_moved_backwards")
    result = {
        "mode": "read_only_paged_observation",
        "source": source,
        "scan_started": math.floor(started),
        "scan_finished": math.ceil(finished),
        "reference_limit": reference_limit,
        "max_entries": max_entries,
        "page_size": page_size,
        "minimum_age_seconds": min_age,
        "complete_within_limits": complete,
        "reference_metadata_errors": errors,
        "uninspected_entries": state.anomalies,
        "entries_inspected": min(state.inspected, max_entries),
        "pages_read": state.pages,
        "counts": {
            name: counts[name]
            for name in (
                "active",
                "pending_cleanup",
                "legacy_unverified",
                "recent_or_unknown_age",
                "indeterminate",
                "potential_unreferenced",
                "unrecognized",
            )
        },
        "active_not_observed": len(active - seen_active) if complete else None,
        "snapshot_eligible": not snapshot_reasons,
        "snapshot_ineligible_reasons": snapshot_reasons,
        "warnings": [
            "Not a deletion list; this scan is not an atomic snapshot.",
            "Database permissions or RLS may hide rows; storage metadata does not prove object contents.",
            "Concurrent changes can be missed between pages; repeat observations do not prove deletion is safe.",
        ],
    }
    if include_paths:
        result["observations"], result["paths_truncated"] = observations, paths_truncated
    return result, sorted(candidates) if result["snapshot_eligible"] else None
