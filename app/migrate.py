"""Explicit migration runner; no implicit DDL on production requests."""

import os
from pathlib import Path

from app.db import db

if __name__ == "__main__":
    if not os.getenv("DATABASE_URL"):
        raise SystemExit("Set DATABASE_URL to the server-side Supabase PostgreSQL DSN")
    with db(write=True) as c:
        c.execute("SELECT pg_advisory_xact_lock(610230001)")
        c.execute("CREATE TABLE IF NOT EXISTS knowly_migrations(name text PRIMARY KEY)")
        c.execute("ALTER TABLE knowly_migrations ENABLE ROW LEVEL SECURITY")
        c.execute("REVOKE ALL ON knowly_migrations FROM anon,authenticated")
        for file in sorted(Path("supabase/migrations").glob("*.sql")):
            if not c.execute(
                "SELECT 1 FROM knowly_migrations WHERE name=?", (file.name,)
            ).fetchone():
                c.executescript(file.read_text())
                c.execute("INSERT INTO knowly_migrations VALUES(?)", (file.name,))
                print("Applied", file.name)
