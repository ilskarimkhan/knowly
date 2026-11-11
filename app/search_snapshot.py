"""Validate the exact document fragments behind a saved or queued search answer."""

import hmac
import re

from fastapi import HTTPException

from app.knowledge import fragment_fingerprint
from app.provenance import allowed, document_origin

_FIELDS = (
    "chunk_id",
    "document_id",
    "name",
    "fragment",
    "context_characters",
    "coverage",
    "fingerprint",
)


def make(sources):
    """Store only bounded metadata, never the document text."""
    if not isinstance(sources, list) or len(sources) > 4:
        raise HTTPException(409, {"code": "SEARCH_SNAPSHOT_UNVERIFIABLE"})
    items, seen = [], set()
    for source in sources:
        if not isinstance(source, dict):
            raise HTTPException(409, {"code": "SEARCH_SNAPSHOT_UNVERIFIABLE"})
        chunk, document, name = (
            source.get("chunk_id"),
            source.get("document_id"),
            source.get("name"),
        )
        number, size = source.get("fragment"), source.get("context_characters")
        coverage, fingerprint = source.get("coverage"), source.get("fingerprint")
        if (
            not isinstance(chunk, str)
            or not 1 <= len(chunk) <= 128
            or chunk in seen
            or not isinstance(document, str)
            or not 1 <= len(document) <= 128
            or not isinstance(name, str)
            or len(name) > 4096
            or type(number) is not int
            or number < 1
            or type(size) is not int
            or not 0 <= size <= 1200
            or coverage not in ("complete", "partial", "unknown")
            or not isinstance(fingerprint, str)
            or not re.fullmatch(r"[0-9a-f]{64}", fingerprint)
        ):
            raise HTTPException(409, {"code": "SEARCH_SNAPSHOT_UNVERIFIABLE"})
        seen.add(chunk)
        items.append({key: source[key] for key in _FIELDS})
    return {"version": 1, "sources": items}


def current(c, user, guard):
    """Fail closed if the source, access, coverage, title or exact text changed."""
    if (
        not isinstance(guard, dict)
        or type(guard.get("version")) is not int
        or guard["version"] != 1
    ):
        return False
    try:
        if make(guard.get("sources")) != guard:
            return False
    except HTTPException:
        return False
    sources = guard["sources"]
    if not sources:
        return True
    ids = [item["chunk_id"] for item in sources]
    marks = ",".join("?" for _ in ids)
    rows = c.execute(
        "SELECT ch.id,ch.document_id,ch.ordinal,ch.text,d.name,d.preview FROM chunks ch "
        "JOIN documents d ON d.id=ch.document_id AND d.user_id=ch.user_id "
        "WHERE ch.user_id=? AND ch.id IN (" + marks + ")",
        (user, *ids),
    ).fetchall()
    from app.agent import source_coverage

    found = {row["id"]: row for row in rows}
    if not allowed(c, user, [document_origin(item["document_id"]) for item in sources]):
        return False
    for item in sources:
        row = found.get(item["chunk_id"])
        if not row or (
            row["document_id"] != item["document_id"]
            or row["ordinal"] + 1 != item["fragment"]
            or row["name"] != item["name"]
            or len(row["text"][:1200]) != item["context_characters"]
            or source_coverage(row["preview"]) != item["coverage"]
            or not hmac.compare_digest(
                fragment_fingerprint(row["document_id"], row["ordinal"], row["text"]),
                item["fingerprint"],
            )
        ):
            return False
    return True
