"""Transactional quotas; no document text or credentials in counters."""

import os
import time

from fastapi import HTTPException


def consume(c, bucket, subject, limit, amount=1, seconds=86400):
    window = int(time.time()) // seconds * seconds
    if amount < 0 or limit < 1 or amount > limit:
        raise HTTPException(429, {"code": "QUOTA_EXCEEDED", "resource": bucket})
    result = c.execute(
        "INSERT INTO quota_counters VALUES(?,?,?,?) ON CONFLICT(bucket,subject,window_start) DO UPDATE SET used=quota_counters.used+excluded.used WHERE quota_counters.used+excluded.used<=?",
        (bucket, subject, window, amount, limit),
    )
    if result.rowcount != 1:
        raise HTTPException(
            429,
            {"code": "QUOTA_EXCEEDED", "resource": bucket},
            headers={"Retry-After": str(window + seconds - int(time.time()))},
        )


def paired(c, bucket, user, user_limit, global_limit, amount=1, seconds=86400):
    # Always acquire the global counter first, also in multi-process workers.
    consume(c, bucket, "global", global_limit, amount, seconds)
    consume(c, bucket, "user:" + user, user_limit, amount, seconds)


def write_request(user, request):
    from app.db import db
    from app.privacy import active

    mutating = request is not None and request.method not in ("GET", "HEAD", "OPTIONS")
    with db(write=mutating) as c:
        if request is None or request.url.path != "/api/privacy/erasure":
            active(c, user)
        if mutating:
            paired(
                c,
                "api_write",
                user,
                int(os.getenv("KNOWLY_WRITES_PER_MINUTE", "120")),
                int(os.getenv("KNOWLY_GLOBAL_WRITES_PER_MINUTE", "1200")),
                seconds=60,
            )
    return user


def register_document(c, user, ident, size):
    from app.db import revision

    revision(c, user)
    if c.execute(
        "SELECT 1 FROM document_sizes WHERE document_id=? AND user_id=?", (ident, user)
    ).fetchone():
        return
    stats = c.execute("SELECT count(*) AS n FROM documents WHERE user_id=?", (user,)).fetchone()
    total = c.execute(
        "SELECT COALESCE(sum(bytes),0) AS n FROM document_sizes WHERE user_id=?", (user,)
    ).fetchone()["n"]
    if stats["n"] > int(os.getenv("KNOWLY_MAX_DOCUMENTS", "200")) or total + size > int(
        os.getenv("KNOWLY_MAX_STORAGE_BYTES", str(200 * 1024 * 1024))
    ):
        raise HTTPException(429, {"code": "STORAGE_QUOTA_EXCEEDED"})
    paired(
        c,
        "upload_bytes",
        user,
        int(os.getenv("KNOWLY_UPLOAD_BYTES_PER_DAY", str(100 * 1024 * 1024))),
        int(os.getenv("KNOWLY_GLOBAL_UPLOAD_BYTES_PER_DAY", str(1024 * 1024 * 1024))),
        amount=size,
    )
    c.execute("INSERT INTO document_sizes VALUES(?,?,?)", (ident, user, size))


def parse_attempt(user):
    from app.db import db

    with db(write=True) as c:
        paired(
            c,
            "parse_attempts",
            user,
            int(os.getenv("KNOWLY_PARSE_ATTEMPTS_PER_DAY", "100")),
            int(os.getenv("KNOWLY_GLOBAL_PARSE_ATTEMPTS_PER_DAY", "1000")),
        )


def embedding_request(user, token_estimate=1):
    from app.db import db

    tokens = max(1, int(token_estimate))
    with db(write=True) as c:
        paired(
            c,
            "embedding_calls",
            user,
            int(os.getenv("KNOWLY_EMBED_CALLS_PER_DAY", "2000")),
            int(os.getenv("KNOWLY_GLOBAL_EMBED_CALLS_PER_DAY", "20000")),
        )
        paired(
            c,
            "embedding_tokens",
            user,
            int(os.getenv("KNOWLY_EMBED_TOKENS_PER_DAY", "2000000")),
            int(os.getenv("KNOWLY_GLOBAL_EMBED_TOKENS_PER_DAY", "20000000")),
            amount=tokens,
        )
