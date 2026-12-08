"""Explicit migration runner and parity validator; no implicit DDL on production requests."""

from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

from app.db import db

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "supabase" / "migrations"
_CREATE_TABLE_RE = re.compile(
    r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+(?:public\.)?([a-zA-Z0-9_]+)\s*\((.*?)\);",
    re.IGNORECASE | re.DOTALL,
)
_USER_ID_COL_RE = re.compile(r"\buser_id\b", re.IGNORECASE)
_STRICT_RLS_MIGRATIONS = (
    "20261030142237_knowly_study_pack_versions.sql",
    "20261207000000_chat_permissions_and_drafts.sql",
    "20261207010000_brain_artifacts_and_memory.sql",
    "20261208000000_chat_public_notes_and_telemetry.sql",
)


def list_migration_files(migrations_dir: Path = MIGRATIONS_DIR) -> list[Path]:
    """Returns chronologically ordered SQL migration files."""
    if not migrations_dir.is_dir():
        return []
    return sorted(p for p in migrations_dir.glob("*.sql") if p.is_file())


def _collect_sqlite_schemas() -> list[str]:
    from app import db as db_mod

    return [
        db_mod.BASE,
        db_mod.SCHEMA,
        db_mod.REVIEW_SCHEMA,
        db_mod.PROVENANCE_SCHEMA,
        db_mod.CONTINUATION_SCHEMA,
        db_mod.SOURCE_EVIDENCE_SCHEMA,
        db_mod.TASK_ACTIONS_SCHEMA,
        db_mod.STUDY_SESSIONS_SCHEMA,
        db_mod.STUDY_VERSIONS_SCHEMA,
        db_mod.OPERATIONS_SCHEMA,
        db_mod.CALENDAR_SCHEMA,
        db_mod.LEARNING_SCHEMA,
        db_mod.REMINDER_SCHEMA,
        db_mod.TELEGRAM_BUSINESS_SCHEMA,
        db_mod.VOICE_SETTINGS_SCHEMA,
        db_mod.AUTH_HUB_SCHEMA,
        db_mod.WEB_WATCHER_SCHEMA,
        db_mod.BRAIN_SCHEMA,
        db_mod.CHAT_PERMISSIONS_SCHEMA,
    ]


def validate_migration_files(migrations_dir: Path = MIGRATIONS_DIR) -> dict:
    """Checks SQL migration coverage against local SQLite schemas and ERASURE_TABLES."""
    from app.schema_guard import ERASURE_TABLES

    files = list_migration_files(migrations_dir)
    if not files:
        return {
            "ok": False,
            "migration_count": 0,
            "files": [],
            "missing_in_migrations": ["<no migration files found>"],
            "missing_in_erasure": [],
            "rls_warnings": ["No SQL migration files found"],
        }

    mig_tables: set[str] = set()
    file_texts: dict[str, str] = {}
    for file in files:
        txt = file.read_text(encoding="utf-8")
        file_texts[file.name] = txt
        for name, _body in _CREATE_TABLE_RE.findall(txt):
            mig_tables.add(name)

    sqlite_tables: set[str] = set()
    user_owned_sqlite_tables: set[str] = set()
    for schema_sql in _collect_sqlite_schemas():
        for name, body in _CREATE_TABLE_RE.findall(schema_sql):
            sqlite_tables.add(name)
            if _USER_ID_COL_RE.search(body):
                user_owned_sqlite_tables.add(name)

    missing_in_migrations = sorted(sqlite_tables - mig_tables)
    erasure_set = set(ERASURE_TABLES) | {"jobs", "account_erasure"}
    missing_in_erasure = sorted(user_owned_sqlite_tables - erasure_set)

    rls_warnings: list[str] = []
    for req_file in _STRICT_RLS_MIGRATIONS:
        txt = file_texts.get(req_file, "")
        if not txt:
            rls_warnings.append(f"Missing required migration: {req_file}")
            continue
        if "ROW LEVEL SECURITY" not in txt or "knowly_backend_only" not in txt:
            rls_warnings.append(f"Missing backend-only RLS policy in {req_file}")

    return {
        "ok": not (missing_in_migrations or missing_in_erasure or rls_warnings),
        "migration_count": len(files),
        "files": [f.name for f in files],
        "sqlite_table_count": len(sqlite_tables),
        "migration_table_count": len(mig_tables),
        "missing_in_migrations": missing_in_migrations,
        "missing_in_erasure": missing_in_erasure,
        "rls_warnings": rls_warnings,
    }


def apply_migrations(
    c,
    *,
    migrations_dir: Path = MIGRATIONS_DIR,
    dry_run: bool = False,
) -> list[str]:
    """Applies pending SQL migrations to PostgreSQL idempotently, or lists pending ones in dry-run."""
    files = list_migration_files(migrations_dir)
    if dry_run:
        has_table = c.execute(
            "SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='knowly_migrations'"
        ).fetchone()
        installed = (
            {row["name"] for row in c.execute("SELECT name FROM knowly_migrations").fetchall()}
            if has_table
            else set()
        )
        return [f.name for f in files if f.name not in installed]

    c.execute("SELECT pg_advisory_xact_lock(610230001)")
    c.execute("CREATE TABLE IF NOT EXISTS knowly_migrations(name text PRIMARY KEY)")
    c.execute("ALTER TABLE knowly_migrations ENABLE ROW LEVEL SECURITY")
    c.execute("REVOKE ALL ON knowly_migrations FROM anon,authenticated")
    applied: list[str] = []
    for file in files:
        if not c.execute("SELECT 1 FROM knowly_migrations WHERE name=?", (file.name,)).fetchone():
            c.executescript(file.read_text(encoding="utf-8"))
            c.execute("INSERT INTO knowly_migrations VALUES(?)", (file.name,))
            applied.append(file.name)
    return applied


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Knowly Supabase/PostgreSQL migration runner")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate migration files against SQLite schema & ERASURE_TABLES without touching DB",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate migrations and list pending files without modifying the database",
    )
    args = parser.parse_args(argv)

    validation = validate_migration_files()
    if args.check or args.dry_run:
        print(
            f"Migrations: {validation['migration_count']} files | "
            f"SQLite tables: {validation.get('sqlite_table_count', 0)} | "
            f"Migration tables: {validation.get('migration_table_count', 0)}"
        )
        if not validation["ok"]:
            if validation["missing_in_migrations"]:
                print("Missing in migrations:", validation["missing_in_migrations"])
            if validation["missing_in_erasure"]:
                print("Missing in ERASURE_TABLES:", validation["missing_in_erasure"])
            if validation["rls_warnings"]:
                print("RLS warnings:", validation["rls_warnings"])
            return 1
        if args.dry_run and os.getenv("DATABASE_URL"):
            with db(read_only=True, initialize=False) as c:
                pending = apply_migrations(c, dry_run=True)
            print("Pending migrations:", pending)
        elif args.dry_run:
            print("Dry-run validation OK (DATABASE_URL not set; offline parity verified).")
        return 0

    if not os.getenv("DATABASE_URL"):
        raise SystemExit("Set DATABASE_URL to the server-side Supabase PostgreSQL DSN")
    if not validation["ok"]:
        raise SystemExit(f"Migration validation failed: {validation}")
    with db(write=True) as c:
        applied = apply_migrations(c, dry_run=False)
        for name in applied:
            print("Applied", name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
