"""Synthetic restore drill on explicitly disposable loopback PostgreSQL and Docker.

Never connect to a project or existing application database. The Docker container
must expose the same loopback port as KNOWLY_TEST_POSTGRES. Both temporary DBs
and the synthetic original are removed on normal completion or exception.
"""

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
from cryptography.fernet import Fernet
from psycopg import sql
from psycopg.conninfo import make_conninfo

from tools.load_probe import database, postgres_admin


def main():
    if os.getenv("KNOWLY_TEST_DISPOSABLE") != "1":
        raise SystemExit("Requires KNOWLY_TEST_DISPOSABLE=1 and an isolated PostgreSQL container")
    admin = postgres_admin(os.getenv("KNOWLY_TEST_POSTGRES", ""))
    container = os.getenv("KNOWLY_RESTORE_CONTAINER", "")
    if not container.startswith("knowly-restore-") or not container.replace("-", "").isalnum():
        raise SystemExit("Requires a disposable container named knowly-restore-*")
    docker_env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in (
            "DOCKER_HOST",
            "DOCKER_CONTEXT",
            "DOCKER_TLS",
            "DOCKER_TLS_VERIFY",
            "DOCKER_CERT_PATH",
        )
    }
    docker = ["docker", "--host=unix:///var/run/docker.sock"]
    port = subprocess.run(
        [*docker, "port", container, "5432/tcp"],
        env=docker_env,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if port != f"127.0.0.1:{urlsplit(admin).port or 5432}":
        raise SystemExit("Container and disposable loopback PostgreSQL port do not match")
    os.environ.update(
        KNOWLY_LOAD_POSTGRES_ADMIN=admin,
        KNOWLY_MODE="cloud",
        KNOWLY_STORAGE="local",
        KNOWLY_ENCRYPTION_KEY=Fernet.generate_key().decode(),
    )
    from app.db import db
    from app.db_pool import close_pools
    from app.documents import activate_original, object_path, original, store_original
    from app.models import Task
    from app.security import decrypt, encrypt
    from app.service import add_task, enqueue

    user, other, document, generation = (str(uuid4()) for _ in range(4))
    target = "knowly_restore_" + uuid4().hex
    began = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="knowly-restore-") as tmp:
        folder = Path(tmp)
        os.environ["KNOWLY_FILE_ROOT"] = str(folder / "originals")
        with database("postgres", folder):
            source_url = os.environ["DATABASE_URL"]
            source_db = psycopg.conninfo.conninfo_to_dict(source_url)["dbname"]
            with db(write=True) as c:
                for ident in (user, other):
                    c.execute("INSERT INTO users VALUES(?,?)", (ident, ident))
                task = add_task(
                    c,
                    user,
                    Task(title="Synthetic", duration_minutes=30, deadline="2030-01-10T12:00:00Z"),
                )
                c.execute(
                    "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                    (document, user, "test.txt", "txt", "{}", "synthetic"),
                )
                activate_original(c, user, document, "txt", generation)
                source = str(uuid4())
                c.execute("INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", "[]"))
                c.execute(
                    "INSERT INTO source_secrets VALUES(?,?,?)",
                    (source, user, encrypt("synthetic-secret")),
                )
                completed = enqueue(c, user, "study", {}, "done")
                unknown = enqueue(c, user, "reply", {}, "unknown")
                c.execute(
                    "UPDATE jobs SET status='completed',result=? WHERE id=?",
                    ('{"status":"done"}', completed),
                )
                c.execute("UPDATE jobs SET status='delivery_unknown' WHERE id=?", (unknown,))
            asyncio.run(store_original(user, document, "txt", b"synthetic original", generation))
            path = folder / "originals" / object_path(user, document, "txt", generation)
            encrypted = path.read_bytes()
            if b"synthetic original" in encrypted or not encrypted.startswith(b"KNOWLY1:"):
                raise RuntimeError("Synthetic original is not encrypted")
            shutil.copytree(folder / "originals", folder / "blob-backup")
            archive = folder / "database.dump"
            with archive.open("wb") as out:
                subprocess.run(
                    [*docker, "exec", container, "pg_dump", "-U", "postgres", "-Fc", source_db],
                    env=docker_env,
                    stdout=out,
                    stderr=subprocess.PIPE,
                    check=True,
                )
            # Demonstrate the actual deletion-after-snapshot hazard without user data.
            with db(write=True) as c:
                c.execute("DELETE FROM tasks WHERE user_id=? AND id=?", (user, task))
            close_pools()
            with psycopg.connect(admin, autocommit=True) as c:
                c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(target)))
            try:
                with archive.open("rb") as data:
                    subprocess.run(
                        [
                            *docker,
                            "exec",
                            "-i",
                            container,
                            "pg_restore",
                            "-U",
                            "postgres",
                            "-d",
                            target,
                            "--no-owner",
                            "--exit-on-error",
                        ],
                        env=docker_env,
                        stdin=data,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                        check=True,
                    )
                os.environ["DATABASE_URL"] = make_conninfo(admin, dbname=target)
                with db() as c:
                    statuses = {
                        r["dedupe_key"]: r["status"]
                        for r in c.execute(
                            "SELECT dedupe_key,status FROM jobs WHERE user_id=?", (user,)
                        ).fetchall()
                    }
                    credentials = decrypt(
                        c.execute(
                            "SELECT ciphertext FROM source_secrets WHERE user_id=?", (user,)
                        ).fetchone()["ciphertext"]
                    )
                    resurrected = bool(
                        c.execute(
                            "SELECT 1 FROM tasks WHERE id=? AND user_id=?", (task, user)
                        ).fetchone()
                    )
                    c.execute("SET LOCAL ROLE authenticated")
                    c.execute("SELECT set_config('request.jwt.claim.sub',?,true)", (other,))
                    cross_owner = c.execute(
                        "SELECT count(*) AS n FROM tasks WHERE id=?", (task,)
                    ).fetchone()["n"]
                    c.execute("SELECT set_config('request.jwt.claim.sub',?,true)", (user,))
                    owner = c.execute(
                        "SELECT count(*) AS n FROM tasks WHERE id=?", (task,)
                    ).fetchone()["n"]
                os.environ["KNOWLY_FILE_ROOT"] = str(folder / "missing-objects")
                from fastapi import HTTPException

                try:
                    asyncio.run(original(user, document, "txt"))
                    missing_detected = False
                except HTTPException as exc:
                    missing_detected = exc.status_code == 404
                shutil.copytree(folder / "blob-backup", folder / "restored-objects")
                os.environ["KNOWLY_FILE_ROOT"] = str(folder / "restored-objects")
                content_ok = asyncio.run(original(user, document, "txt")) == b"synthetic original"
                saved_key = os.environ["KNOWLY_ENCRYPTION_KEY"]
                os.environ["KNOWLY_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
                try:
                    try:
                        asyncio.run(original(user, document, "txt"))
                        wrong_key_rejected = False
                    except HTTPException as exc:
                        wrong_key_rejected = exc.status_code == 503
                finally:
                    os.environ["KNOWLY_ENCRYPTION_KEY"] = saved_key
                checks = {
                    "owner_access": owner == 1,
                    "cross_owner_blocked": cross_owner == 0,
                    "encrypted_original_restored": content_ok,
                    "wrong_key_rejected": wrong_key_rejected,
                    "database_dump_excludes_objects": missing_detected,
                    "credentials_decrypt": credentials == "synthetic-secret",
                    "receipts_preserved": statuses
                    == {"done": "completed", "unknown": "delivery_unknown"},
                    "post_snapshot_deletion_resurrected": resurrected,
                }
                report = {
                    "scope": "synthetic_disposable_postgres_and_local_encrypted_objects",
                    "checks": checks,
                    "passed": all(checks.values()),
                    "safe_for_real_restore": False,
                    "elapsed_seconds": round(time.monotonic() - began, 2),
                    "limitation": "Deletion after backup reappears after restore; no independent deletion ledger or replay is implemented. Supabase Storage and managed restore are not tested.",
                }
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 0 if report["passed"] else 1
            finally:
                close_pools()
                with psycopg.connect(admin, autocommit=True) as c:
                    c.execute(
                        sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(target))
                    )
                os.environ["DATABASE_URL"] = source_url


if __name__ == "__main__":
    raise SystemExit(main())
