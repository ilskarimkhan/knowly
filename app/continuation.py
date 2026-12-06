"""Durable extraction spans with leases; scanned text is not a recall guarantee.

All operations run inside the caller's write transaction, including AI response
and proposal persistence. Never hold that transaction over a provider request.
"""

import hashlib
import time
from uuid import uuid4

from fastapi import HTTPException

from app.db import revision
from app.provenance import document_agent_origins, require

MAX_TEXT = 200000
WINDOW = 6000
MIN_SPLIT = 128
LEASE_SECONDS = 180


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _document(c, user, ident, expected_text):
    if not isinstance(expected_text, str):
        raise HTTPException(422, "Invalid document text")
    row = c.execute("SELECT text FROM documents WHERE user_id=? AND id=?", (user, ident)).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    require(c, user, document_agent_origins(c, user, ident))
    if row["text"] != expected_text:
        raise HTTPException(409, "Document changed; restart extraction")
    if len(expected_text) > MAX_TEXT:
        raise HTTPException(413, "Document text exceeds extraction limit")
    return digest(expected_text)


def _partition(text, left, right, maximum=WINDOW):
    """Adjacent exact Python string offsets; never infer assignments from boundaries."""
    result = []
    while right - left > maximum:
        end = left + maximum
        boundary = text.rfind("\n", left + maximum // 2, end)
        if boundary >= 0:
            end = boundary + 1
        result.append((left, end))
        left = end
    if left < right:
        result.append((left, right))
    return result


def _progress(c, user, ident, expected_digest):
    rows = c.execute(
        "SELECT start_offset,end_offset,status FROM extraction_spans WHERE user_id=? AND document_id=? AND digest=? AND status<>'split' ORDER BY start_offset,end_offset",
        (user, ident, expected_digest),
    ).fetchall()
    session = c.execute(
        "SELECT total_chars FROM extraction_sessions WHERE user_id=? AND document_id=? AND digest=?",
        (user, ident, expected_digest),
    ).fetchone()
    if not session:
        raise HTTPException(409, "Extraction session changed")
    completed = [r for r in rows if r["status"] == "completed"]
    return {
        "total_chars": session["total_chars"],
        "examined_chars": sum(r["end_offset"] - r["start_offset"] for r in completed),
        "completed_spans": len(completed),
        "remaining_spans": sum(r["status"] in ("pending", "leased") for r in rows),
        "unresolved_spans": sum(r["status"] == "unresolved" for r in rows),
        "text_scanned": all(r["status"] == "completed" for r in rows),
        "recall_verified": False,
    }


def _start(c, user, ident, text, expected_digest, now):
    session = c.execute(
        "SELECT digest FROM extraction_sessions WHERE user_id=? AND document_id=?", (user, ident)
    ).fetchone()
    if session and session["digest"] == expected_digest:
        return
    if session:
        # Keep request fingerprints, but discard ranges and invalidate live work.
        c.execute("DELETE FROM extraction_spans WHERE user_id=? AND document_id=?", (user, ident))
        c.execute(
            "UPDATE extraction_receipts SET outcome='superseded',lease_token=NULL WHERE user_id=? AND document_id=? AND outcome IN ('leased','retryable')",
            (user, ident),
        )
        c.execute(
            "UPDATE extraction_sessions SET digest=?,total_chars=?,created_at=? WHERE user_id=? AND document_id=?",
            (expected_digest, len(text), now, user, ident),
        )
    else:
        c.execute(
            "INSERT INTO extraction_sessions VALUES(?,?,?,?,?)",
            (user, ident, expected_digest, len(text), now),
        )
    for left, right in _partition(text, 0, len(text)):
        c.execute(
            "INSERT INTO extraction_spans VALUES(?,?,?,?,?,'pending',NULL,NULL,NULL)",
            (user, ident, expected_digest, left, right),
        )


def reserve(
    c, user, ident, text, request_id, *, fingerprint=None, now=None, lease_seconds=LEASE_SECONDS
):
    """Return a lease, idempotent receipt, busy state, or honest scanned status."""
    if not isinstance(request_id, str) or not 1 <= len(request_id) <= 200:
        raise HTTPException(422, "Invalid extraction request ID")
    if not isinstance(lease_seconds, (int, float)) or not 1 <= lease_seconds <= 600:
        raise HTTPException(422, "Invalid extraction lease")
    now = time.time() if now is None else now
    revision(c, user)
    expected_digest = _document(c, user, ident, text)
    fingerprint = (
        fingerprint
        or hashlib.sha256((ident + ":" + expected_digest + ":" + request_id).encode()).hexdigest()
    )
    if not isinstance(fingerprint, str) or not 1 <= len(fingerprint) <= 128:
        raise HTTPException(422, "Invalid extraction request fingerprint")
    _start(c, user, ident, text, expected_digest, now)
    receipt = c.execute(
        "SELECT * FROM extraction_receipts WHERE user_id=? AND document_id=? AND request_id=?",
        (user, ident, request_id),
    ).fetchone()
    if receipt and receipt["request_fingerprint"] != fingerprint:
        raise HTTPException(409, "Request ID already used for different input")
    if receipt and receipt["outcome"] not in ("leased", "retryable"):
        return {
            "status": receipt["outcome"],
            "digest": expected_digest,
            "start": receipt["start_offset"],
            "end": receipt["end_offset"],
            "proposal_id": receipt["proposal_id"],
            "replayed": True,
            "progress": _progress(c, user, ident, expected_digest),
        }
    row = c.execute(
        "SELECT * FROM extraction_spans WHERE user_id=? AND document_id=? AND digest=? AND status IN ('pending','leased','unresolved') ORDER BY start_offset,end_offset LIMIT 1",
        (user, ident, expected_digest),
    ).fetchone()
    if not row:
        return {
            "status": "scanned",
            "digest": expected_digest,
            "progress": _progress(c, user, ident, expected_digest),
        }
    if row["status"] == "unresolved":
        return {
            "status": "unresolved",
            "digest": expected_digest,
            "start": row["start_offset"],
            "end": row["end_offset"],
            "progress": _progress(c, user, ident, expected_digest),
        }
    if row["status"] == "leased" and row["lease_until"] > now:
        return {
            "status": "busy",
            "digest": expected_digest,
            "progress": _progress(c, user, ident, expected_digest),
        }
    if row["status"] == "leased" and row["request_id"] != request_id:
        c.execute(
            "UPDATE extraction_receipts SET outcome='superseded',lease_token=NULL WHERE user_id=? AND document_id=? AND request_id=? AND outcome='leased'",
            (user, ident, row["request_id"]),
        )
    token = str(uuid4())
    left, right = row["start_offset"], row["end_offset"]
    c.execute(
        "UPDATE extraction_spans SET status='leased',lease_token=?,lease_until=?,request_id=? WHERE user_id=? AND document_id=? AND digest=? AND start_offset=? AND end_offset=?",
        (token, now + lease_seconds, request_id, user, ident, expected_digest, left, right),
    )
    c.execute(
        "INSERT INTO extraction_receipts VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id,document_id,request_id) DO UPDATE SET digest=excluded.digest,outcome=excluded.outcome,start_offset=excluded.start_offset,end_offset=excluded.end_offset,lease_token=excluded.lease_token,proposal_id=NULL",
        (user, ident, expected_digest, request_id, "leased", left, right, token, None, fingerprint),
    )
    return {
        "status": "leased",
        "digest": expected_digest,
        "start": left,
        "end": right,
        "token": token,
        "text": text[left:right],
        "progress": _progress(c, user, ident, expected_digest),
    }


def finalize(
    c, user, ident, text, request_id, lease, candidate_count, proposal_id=None, *, now=None
):
    """Commit under same transaction as any proposal/conversation creation.

    Count >=8 cannot establish completeness: discard that model output and split
    the interval; callers MUST NOT commit its proposals. At minimum span size it
    remains unresolved, never silently advances.
    """
    if type(candidate_count) is not int or candidate_count < 0 or candidate_count > 8:
        raise HTTPException(422, "Invalid candidate count")
    now = time.time() if now is None else now
    revision(c, user)
    expected_digest = _document(c, user, ident, text)
    if expected_digest != lease.get("digest"):
        raise HTTPException(409, "Document changed; restart extraction")
    left, right, token = lease.get("start"), lease.get("end"), lease.get("token")
    row = c.execute(
        "SELECT * FROM extraction_spans WHERE user_id=? AND document_id=? AND digest=? AND start_offset=? AND end_offset=? AND status='leased' AND request_id=? AND lease_token=?",
        (user, ident, expected_digest, left, right, request_id, token),
    ).fetchone()
    if not row or row["lease_until"] <= now:
        raise HTTPException(409, "Extraction lease expired or changed")
    if candidate_count >= 8:
        if proposal_id is not None:
            raise HTTPException(409, "Saturated result cannot be committed")
        if right - left <= MIN_SPLIT * 2:
            outcome = "unresolved"
        else:
            midpoint = left + (right - left) // 2
            boundary = text.rfind("\n", left + MIN_SPLIT, midpoint)
            if boundary >= 0 and right - boundary - 1 >= MIN_SPLIT:
                midpoint = boundary + 1
            for start, end in ((left, midpoint), (midpoint, right)):
                c.execute(
                    "INSERT INTO extraction_spans VALUES(?,?,?,?,?,'pending',NULL,NULL,NULL)",
                    (user, ident, expected_digest, start, end),
                )
            outcome = "split"
    else:
        if bool(proposal_id) != bool(candidate_count):
            raise HTTPException(422, "Proposal must match the candidate count")
        if (
            proposal_id
            and not c.execute(
                "SELECT 1 FROM proposals WHERE id=? AND user_id=? AND status='pending'",
                (proposal_id, user),
            ).fetchone()
        ):
            raise HTTPException(409, "Owned pending proposal required")
        outcome = "completed"
    c.execute(
        "UPDATE extraction_spans SET status=?,lease_token=NULL,lease_until=NULL WHERE user_id=? AND document_id=? AND digest=? AND start_offset=? AND end_offset=? AND lease_token=?",
        (outcome, user, ident, expected_digest, left, right, token),
    )
    c.execute(
        "UPDATE extraction_receipts SET outcome=?,lease_token=NULL,proposal_id=? WHERE user_id=? AND document_id=? AND request_id=? AND lease_token=?",
        (outcome, proposal_id, user, ident, request_id, token),
    )
    return {
        "status": outcome,
        "digest": expected_digest,
        "start": left,
        "end": right,
        "proposal_id": proposal_id,
        "progress": _progress(c, user, ident, expected_digest),
    }


def release(c, user, ident, request_id, token):
    """Release failed AI work without requiring revoked document permission."""
    revision(c, user)
    changed = c.execute(
        "UPDATE extraction_spans SET status='pending',lease_token=NULL,lease_until=NULL,request_id=NULL WHERE user_id=? AND document_id=? AND status='leased' AND request_id=? AND lease_token=?",
        (user, ident, request_id, token),
    ).rowcount
    if changed:
        c.execute(
            "UPDATE extraction_receipts SET outcome='retryable',lease_token=NULL WHERE user_id=? AND document_id=? AND request_id=? AND lease_token=?",
            (user, ident, request_id, token),
        )
    return bool(changed)
