"""Reproducible SQLite backup & restore verification drill for Knowly (Gate D / F13)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from app.db import db, revision
from app.models import Schedule, Slot, Task
from app.provenance import allowed as provenance_allowed
from app.provenance import origins_for
from app.schema_guard import check_erasure_schema
from app.service import add_task, save_schedule

CRITICAL_TABLES: tuple[str, ...] = (
    "users",
    "schedules",
    "schedule_details",
    "sources",
    "source_options",
    "messages",
    "message_details",
    "tasks",
    "task_details",
    "artifact_origins",
    "chat_permissions",
    "chat_context_messages",
    "chat_reply_drafts",
    "study_pack_versions",
    "study_pack_attempts",
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _table_digests(conn: sqlite3.Connection) -> dict[str, dict]:
    conn.row_factory = sqlite3.Row
    stats: dict[str, dict] = {}
    for table in CRITICAL_TABLES:
        rows = conn.execute(f"SELECT * FROM {table}").fetchall()
        normalized = sorted(
            json.dumps([row[col] for col in row.keys()], ensure_ascii=False, sort_keys=True)
            for row in rows
        )
        digest = hashlib.sha256("\n".join(normalized).encode("utf-8")).hexdigest()
        stats[table] = {"count": len(rows), "sha256": digest}
    return stats


def create_sqlite_backup(source_db: Path, backup_db: Path, manifest_path: Path) -> dict:
    """Creates an atomic WAL-safe SQLite snapshot and cryptographic manifest."""
    backup_db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(source_db))) as src:
        with closing(sqlite3.connect(str(backup_db))) as dst:
            src.backup(dst)
    with closing(sqlite3.connect(str(backup_db))) as check_conn:
        tables = _table_digests(check_conn)

    manifest = {
        "created_at": time.time(),
        "backup_file": backup_db.name,
        "size_bytes": backup_db.stat().st_size,
        "sha256": sha256_file(backup_db),
        "tables": tables,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def verify_backup_integrity(backup_db: Path, manifest_path: Path) -> bool:
    """Verifies backup existence, byte size, and SHA-256 against manifest."""
    if not backup_db.is_file() or not manifest_path.is_file():
        return False
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if backup_db.stat().st_size != manifest.get("size_bytes"):
        return False
    return sha256_file(backup_db) == manifest.get("sha256")


def restore_and_verify(backup_db: Path, manifest_path: Path, target_db: Path) -> dict:
    """Restores a verified backup into a clean DB and verifies integrity, schema & data."""
    if not verify_backup_integrity(backup_db, manifest_path):
        raise ValueError("Backup integrity verification failed: checksum or size mismatch")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    target_db.parent.mkdir(parents=True, exist_ok=True)
    if target_db.exists():
        target_db.unlink()

    with closing(sqlite3.connect(str(backup_db))) as src:
        with closing(sqlite3.connect(str(target_db))) as dst:
            src.backup(dst)

    with closing(sqlite3.connect(str(target_db))) as conn:
        integrity = conn.execute("PRAGMA integrity_check").fetchall()
        if integrity != [("ok",)]:
            raise ValueError(f"SQLite integrity_check failed: {integrity}")
        fk_issues = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_issues:
            raise ValueError(f"SQLite foreign_key_check failed: {fk_issues}")
        restored_tables = _table_digests(conn)

    if restored_tables != manifest["tables"]:
        raise ValueError("Restored table counts or content digests do not match backup manifest")

    prev_db = os.environ.get("KNOWLY_DB")
    prev_role = os.environ.get("KNOWLY_NODE_ROLE")
    os.environ["KNOWLY_DB"] = str(target_db)
    os.environ["KNOWLY_NODE_ROLE"] = "device"
    try:
        with db(read_only=True, initialize=False) as c:
            check_erasure_schema(c)
            task_rows = c.execute("SELECT id, user_id FROM tasks").fetchall()
            provenance_ok = True
            for tr in task_rows:
                origs = origins_for(c, tr["user_id"], "task", tr["id"])
                if not origs or not provenance_allowed(c, tr["user_id"], origs):
                    provenance_ok = False
                    break
    finally:
        if prev_db is None:
            os.environ.pop("KNOWLY_DB", None)
        else:
            os.environ["KNOWLY_DB"] = prev_db
        if prev_role is None:
            os.environ.pop("KNOWLY_NODE_ROLE", None)
        else:
            os.environ["KNOWLY_NODE_ROLE"] = prev_role

    if not provenance_ok:
        raise ValueError("Restored task provenance validation failed")

    return {
        "ok": True,
        "sha256": manifest["sha256"],
        "size_bytes": manifest["size_bytes"],
        "integrity_check": "ok",
        "erasure_schema_ok": True,
        "provenance_verified": True,
        "tables_verified": restored_tables,
    }


def _seed_synthetic_source(db_path: Path) -> None:
    user_id = str(uuid4())
    source_id = str(uuid4())
    msg_id = str(uuid4())
    chat_perm_id = str(uuid4())
    ctx_id = str(uuid4())
    draft_id = str(uuid4())
    ver_id = str(uuid4())
    now = time.time()

    prev_db = os.environ.get("KNOWLY_DB")
    prev_role = os.environ.get("KNOWLY_NODE_ROLE")
    os.environ["KNOWLY_DB"] = str(db_path)
    os.environ["KNOWLY_NODE_ROLE"] = "device"
    try:
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (user_id, hashlib.sha256(b"drill-token").hexdigest()),
            )
            revision(c, user_id)
            save_schedule(
                c,
                user_id,
                Schedule(
                    timezone="Asia/Almaty",
                    available_windows=[Slot(weekday=0, start="09:00", end="18:00")],
                ),
            )
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (source_id, user_id, "telegram", json.dumps(["-100999"])),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,1)",
                (source_id, user_id, json.dumps(["777"])),
            )
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (msg_id, user_id, source_id, "ev-drill-1", "Сдать ДЗ до 20.12 18:00"),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (msg_id, user_id, "-100999", "ev-drill-1", "2026-12-07T10:00:00+00:00", "source"),
            )
            task_id = add_task(
                c,
                user_id,
                Task(
                    title="ДЗ по физике",
                    duration_minutes=45,
                    deadline="2026-12-20T18:00:00+05:00",
                    message_id=msg_id,
                    subject="Физика",
                ),
            )
            c.execute(
                "INSERT INTO chat_permissions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    chat_perm_id,
                    user_id,
                    source_id,
                    "telegram",
                    "-100999",
                    "Физика БИВТ",
                    "group",
                    "draft_approve",
                    "schedule_and_tasks",
                    3,
                    0,
                    "777",
                    None,
                    1,
                    now,
                    now,
                ),
            )
            c.execute(
                "INSERT INTO chat_context_messages VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    ctx_id,
                    user_id,
                    source_id,
                    "telegram",
                    "-100999",
                    "ext-1",
                    "Лектор",
                    "100",
                    "Сдать ДЗ до 20.12 18:00",
                    msg_id,
                    now,
                ),
            )
            c.execute(
                "INSERT INTO chat_reply_drafts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                (
                    draft_id,
                    user_id,
                    "telegram",
                    "-100999",
                    "Физика БИВТ",
                    "ext-2",
                    "Студент",
                    "Когда сдавать ДЗ?",
                    "Сдать ДЗ нужно до 20.12 18:00.",
                    "draft_approve",
                    "pending",
                    0.9,
                    "777",
                    json.dumps([msg_id]),
                    now,
                    now,
                ),
            )
            c.execute(
                "INSERT INTO study_pack_versions VALUES(?,?,?,?,?)",
                (ver_id, user_id, task_id, json.dumps({"title": "Физика"}), "2026-12-07T10:00:00Z"),
            )
            c.execute(
                "INSERT INTO study_pack_attempts VALUES(?,?,?,?,?,?,?)",
                (str(uuid4()), user_id, ver_id, "q1", "req-drill-1", 1, "2026-12-07T10:05:00Z"),
            )
    finally:
        if prev_db is None:
            os.environ.pop("KNOWLY_DB", None)
        else:
            os.environ["KNOWLY_DB"] = prev_db
        if prev_role is None:
            os.environ.pop("KNOWLY_NODE_ROLE", None)
        else:
            os.environ["KNOWLY_NODE_ROLE"] = prev_role


def run_backup_restore_drill(
    *,
    source_db: Path | None = None,
    work_dir: Path | None = None,
) -> dict:
    """Executes an isolated end-to-end backup, checksum validation, restore, and provenance check."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        root = Path(work_dir) if work_dir else Path(tmp_dir)
        root.mkdir(parents=True, exist_ok=True)
        src = Path(source_db) if source_db else root / "source.db"
        if source_db is None:
            _seed_synthetic_source(src)
        backup = root / "backup.db"
        manifest = root / "manifest.json"
        restored = root / "restored.db"

        create_sqlite_backup(src, backup, manifest)
        return restore_and_verify(backup, manifest, restored)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-db", type=Path, default=None, help="Existing SQLite DB path")
    parser.add_argument("--work-dir", type=Path, default=None, help="Directory for drill outputs")
    args = parser.parse_args(argv)

    result = run_backup_restore_drill(source_db=args.source_db, work_dir=args.work_dir)
    print(
        f"Verified {len(result['tables_verified'])} critical tables | "
        f"sha256={result['sha256'][:16]}... | size={result['size_bytes']}B | "
        f"integrity={result['integrity_check']} | erasure_schema={result['erasure_schema_ok']} | "
        f"provenance={result['provenance_verified']}"
    )
    print("BACKUP_RESTORE_DRILL: OK")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
