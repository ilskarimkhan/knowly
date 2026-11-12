"""Revocation first, durable erasure second. Backups/provider copies are separate."""

import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException

from app.db import db
from app.schema_guard import check_erasure_schema, erasure_tables


def ensure_erasure_schema(c):
    try:
        check_erasure_schema(c)
    except Exception:
        raise HTTPException(503, {"code": "ERASURE_SCHEMA_UNAVAILABLE"}) from None


def active(c, user):
    if c.execute("SELECT 1 FROM account_erasure WHERE user_id=?", (user,)).fetchone():
        raise HTTPException(403, {"code": "ACCOUNT_ERASURE_REQUESTED"})


def request_erasure(c, user):
    from app.db import revision
    from app.service import enqueue

    # Refuse a destructive workflow if this build's erasure tables are absent.
    ensure_erasure_schema(c)
    revision(c, user)
    job = enqueue(c, user, "erase_account", {}, "erase-account")
    # Existing network/parser calls can finish and compensate before originals are purged.
    c.execute("UPDATE jobs SET available_at=? WHERE id=?", (time.time() + 450, job))
    c.execute("DELETE FROM cloud_grants WHERE user_id=?", (user,))
    c.execute("UPDATE source_options SET enabled=0 WHERE user_id=?", (user,))
    c.execute(
        "UPDATE jobs SET status='cancelled',payload='{}',result=NULL,error=NULL WHERE user_id=? AND kind<>'erase_account'",
        (user,),
    )
    c.execute(
        "INSERT INTO account_erasure VALUES(?,?,?,NULL)",
        (user, "pending", datetime.now(timezone.utc).isoformat()),
    )
    return {"status": "pending", "job_id": job, "access_revoked": True}


async def erase_account(user):
    from app.documents import delete_original, storage_headers, storage_mode
    from app.http_client import http_client

    UUID(user)  # User IDs become storage paths; no arbitrary directory removal.
    with db(read_only=True, initialize=False) as c:
        # Check again in case the schema changed after the request was queued.
        # This must happen before Storage or Auth is modified.
        ensure_erasure_schema(c)
        state = c.execute("SELECT status FROM account_erasure WHERE user_id=?", (user,)).fetchone()
        if not state:
            raise HTTPException(409, "Erasure was not requested")
        if state["status"] == "completed":
            return {"status": "completed"}
        originals = c.execute("SELECT id,kind FROM documents WHERE user_id=?", (user,)).fetchall()
    if storage_mode() == "supabase":
        # List the whole account prefix, including orphaned originals left by failures.
        origin = os.environ["SUPABASE_URL"].rstrip("/")
        async with http_client() as client:
            for _ in range(1000):
                response = await client.post(
                    origin + "/storage/v1/object/list/knowly-private",
                    headers=storage_headers(),
                    json={"prefix": user, "limit": 100, "offset": 0},
                    timeout=30,
                )
                if response.status_code != 200:
                    raise HTTPException(502, "Storage erasure listing failed")
                rows = response.json()
                if not rows:
                    break
                paths = []
                for folder in rows:
                    try:
                        document_id = str(UUID(folder["name"]))
                    except (ValueError, KeyError):
                        raise HTTPException(503, "Unexpected storage folder") from None
                    prefix = user + "/" + document_id
                    children = await client.post(
                        origin + "/storage/v1/object/list/knowly-private",
                        headers=storage_headers(),
                        json={"prefix": prefix, "limit": 100, "offset": 0},
                        timeout=30,
                    )
                    if children.status_code != 200:
                        raise HTTPException(502, "Storage erasure listing failed")
                    for child in children.json():
                        name = child["name"]
                        if "/" in name or name in (".", "..") or not child.get("id"):
                            raise HTTPException(503, "Unexpected storage object")
                        paths.append(prefix + "/" + name)
                if not paths:
                    raise HTTPException(503, "Storage deletion made no progress")
                removed = await client.request(
                    "DELETE",
                    origin + "/storage/v1/object/knowly-private",
                    headers=storage_headers(),
                    json={"prefixes": paths},
                    timeout=30,
                )
                if removed.status_code not in (200, 204):
                    raise HTTPException(502, "Storage erasure failed")
            else:
                raise HTTPException(503, "Storage erasure requires another pass")
    else:
        for row in originals:
            await delete_original(user, row["id"], row["kind"])
        root = Path(os.getenv("KNOWLY_FILE_ROOT", "work/files")).resolve()
        directory = root / user
        if directory.is_symlink():
            raise HTTPException(503, "Unexpected local storage symlink")
        shutil.rmtree(directory, ignore_errors=False) if directory.exists() else None
    with db(write=True) as c:
        if c.postgres:
            c.execute(
                "SELECT revision FROM user_state WHERE user_id=? FOR UPDATE", (user,)
            ).fetchone()
        # Children before parents on both engines. The receipt and erasure job
        # survive, so an Auth failure or interrupted process can be retried.
        for table in erasure_tables(c):
            c.execute(f"DELETE FROM {table} WHERE user_id=?", (user,))
        c.execute("DELETE FROM quota_counters WHERE subject=?", ("user:" + user,))
        c.execute("DELETE FROM users WHERE id=?", (user,))
        c.execute("DELETE FROM jobs WHERE user_id=? AND kind<>'erase_account'", (user,))
    if os.getenv("KNOWLY_AUTH_MODE") == "supabase":
        async with http_client() as client:
            removed = await client.delete(
                os.environ["SUPABASE_URL"].rstrip("/") + "/auth/v1/admin/users/" + user,
                headers=storage_headers(),
                timeout=30,
            )
        if removed.status_code not in (200, 204, 404):
            raise HTTPException(502, "Auth identity erasure failed")
    with db(write=True) as c:
        c.execute(
            "UPDATE account_erasure SET status='completed',completed_at=? WHERE user_id=?",
            (datetime.now(timezone.utc).isoformat(), user),
        )
    return {"status": "completed", "backup_retention": "operator_policy_required"}
