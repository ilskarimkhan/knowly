"""Read-only, per-account observations of originals; never authorizes deletion."""

import json
import os
import stat
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException

from app.documents import MIMES, object_path


def canonical_uuid(value):
    value = str(value)
    if str(UUID(value)) != value:
        raise ValueError("Noncanonical identifier")
    return value


def parse_path(path, user):
    parts = path.split("/")
    if len(parts) != 3 or parts[0] != user:
        raise ValueError("Unrecognized object path")
    document = canonical_uuid(parts[1])
    stem, sep, ext = parts[2].rpartition(".")
    if not sep or ext not in MIMES:
        raise ValueError("Unrecognized original type")
    if stem == "original":
        generation = None
    elif stem.startswith("original-"):
        generation = canonical_uuid(stem[len("original-") :])
    else:
        raise ValueError("Unrecognized original name")
    if object_path(user, document, ext, generation) != path:
        raise ValueError("Noncanonical original path")
    return document, ext, generation


def timestamp(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise ValueError("Invalid timestamp")
    if parsed.tzinfo is None:
        raise ValueError("Timestamp has no timezone")
    return parsed.astimezone(timezone.utc).timestamp()


def references(c, user, limit):
    """Bounded metadata only; does not read documents, tokens or file content."""
    documents = c.execute(
        "SELECT d.id,d.kind,o.generation,o.kind AS pointer_kind FROM documents d "
        "LEFT JOIN document_originals o ON o.user_id=d.user_id AND o.document_id=d.id "
        "WHERE d.user_id=? ORDER BY d.id LIMIT ?",
        (user, limit + 1),
    ).fetchall()
    jobs = c.execute(
        "SELECT CASE WHEN length(payload)<=2048 THEN payload ELSE NULL END AS payload "
        "FROM jobs WHERE user_id=? AND kind='delete_original' "
        "AND status IN ('pending','running','failed') ORDER BY id LIMIT ?",
        (user, limit + 1),
    ).fetchall()
    complete = len(documents) <= limit and len(jobs) <= limit
    active, pending = set(), set()
    invalid = 0
    for row in documents[:limit]:
        try:
            doc, kind, generation = canonical_uuid(row["id"]), row["kind"], row["generation"]
            if generation is not None:
                canonical_uuid(generation)
                if row["pointer_kind"] != kind:
                    raise ValueError("Inconsistent original pointer")
            active.add(object_path(user, doc, kind, generation))
        except (ValueError, TypeError, AttributeError, KeyError, HTTPException):
            invalid += 1
    for row in jobs[:limit]:
        try:
            raw = row["payload"]
            if not isinstance(raw, str) or len(raw) > 2048:
                raise ValueError("Invalid cleanup payload")
            payload = json.loads(raw)
            doc = canonical_uuid(payload["document_id"])
            kind, generation = payload["kind"], payload.get("generation")
            if generation is not None:
                canonical_uuid(generation)
            pending.add(object_path(user, doc, kind, generation))
        except (ValueError, TypeError, KeyError, AttributeError, HTTPException):
            invalid += 1
    return active, pending, complete and invalid == 0, invalid


def local_objects(root, user, limit):
    """Scan only the selected account, without following symlinks or reading bytes."""
    root = Path(root)
    if root.is_symlink():
        raise ValueError("Storage root is a symlink")
    if not root.is_dir():
        raise ValueError("Storage root is not a directory")
    account = root / user
    if account.is_symlink():
        raise ValueError("Account path is a symlink")
    if not account.exists():
        return [], True, 0
    if not account.is_dir():
        raise ValueError("Account path is not a directory")
    items, inspected, complete, anomalies = [], 0, True, 0

    def visit_entries(path):
        nonlocal inspected, complete
        with os.scandir(path) as it:
            for entry in it:
                inspected += 1
                if inspected > limit:
                    complete = False
                    return
                yield entry

    for folder in visit_entries(account):
        try:
            canonical_uuid(folder.name)
            if not folder.is_dir(follow_symlinks=False):
                raise ValueError("Unexpected account entry")
        except (ValueError, OSError):
            complete, anomalies = False, anomalies + 1
            continue
        try:
            for entry in visit_entries(folder.path):
                try:
                    info = entry.stat(follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode):
                        raise ValueError("Unexpected file type")
                    items.append(
                        (f"{user}/{folder.name}/{entry.name}", max(info.st_mtime, info.st_ctime))
                    )
                except (ValueError, OSError):
                    complete, anomalies = False, anomalies + 1
            if not complete and inspected > limit:
                break
        except OSError:
            complete, anomalies = False, anomalies + 1
    return items, complete, anomalies


def supabase_objects(c, user, limit):
    """Read Storage's metadata only; row-level security may hide objects."""
    if not c.postgres:
        raise ValueError("Supabase metadata requires PostgreSQL")
    rows = c.execute(
        "SELECT name,created_at,updated_at FROM storage.objects "
        "WHERE bucket_id=? AND name LIKE ? ORDER BY name LIMIT ?",
        ("knowly-private", user + "/%", limit + 1),
    ).fetchall()
    items = []
    for row in rows[:limit]:
        try:
            when = max(timestamp(row["created_at"]), timestamp(row["updated_at"]))
        except (ValueError, TypeError, OverflowError):
            when = None
        items.append((row["name"], when))
    return items, len(rows) <= limit, 0


def audit(c, user, source, *, root=None, limit=10000, min_age=86400, include_paths=False, now=None):
    user = canonical_uuid(user)
    if not 1 <= limit <= 50000 or min_age < 86400:
        raise ValueError("Invalid audit bounds")
    now = datetime.now(timezone.utc).timestamp() if now is None else now
    active, pending, references_complete, invalid = references(c, user, limit)
    if source == "local":
        items, listing_complete, anomalies = local_objects(root, user, limit)
    elif source == "supabase":
        items, listing_complete, anomalies = supabase_objects(c, user, limit)
    else:
        raise ValueError("Invalid storage source")
    counts = Counter()
    paths = []
    observed = set()
    known = []
    for path, modified in items:
        try:
            _, _, generation = parse_path(path, user)
        except (ValueError, TypeError, AttributeError):
            counts["unrecognized"] += 1
            listing_complete = False
            continue
        known.append((path, modified, generation))
    for path, modified, generation in known:
        observed.add(path)
        if path in active:
            label = "active"
        elif path in pending:
            label = "pending_cleanup"
        elif generation is None:
            label = "legacy_unverified"
        elif modified is None or modified > now - min_age:
            label = "recent_or_unknown_age"
        elif not references_complete or not listing_complete:
            label = "indeterminate"
        else:
            label = "potential_unreferenced"
        counts[label] += 1
        if include_paths and label not in ("active", "pending_cleanup"):
            paths.append({"path": path, "observation": label})
    complete = references_complete and listing_complete and anomalies == 0
    missing = sorted(active - observed) if complete else None
    result = {
        "mode": "read_only_observation",
        "source": source,
        "scanned_at": datetime.fromtimestamp(now, timezone.utc).isoformat(),
        "limits": {"entries": limit, "minimum_age_seconds": min_age},
        "complete_within_limits": complete,
        "reference_metadata_errors": invalid,
        "uninspected_entries": anomalies,
        "storage_objects_seen": len(items),
        "counts": {
            key: counts[key]
            for key in (
                "active",
                "pending_cleanup",
                "legacy_unverified",
                "recent_or_unknown_age",
                "indeterminate",
                "potential_unreferenced",
                "unrecognized",
            )
        },
        "active_not_observed": len(missing) if missing is not None else None,
        "warnings": [
            "Observations are not a deletion list; storage and database may change during the scan.",
            "An active original not observed is not proof of data loss.",
            "Database permissions or RLS may hide document and job rows.",
        ]
        + (
            ["PostgreSQL permissions or RLS may hide Supabase Storage objects."]
            if source == "supabase"
            else []
        ),
    }
    if include_paths:
        result["observations"] = paths
        result["active_paths_not_observed"] = missing
    return result
