"""Validate injected server configuration without printing credential values."""

import argparse
import os
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--database", action="store_true", help="Also run read-only database readiness checks"
    )
    args = parser.parse_args()
    errors = []
    required = (
        "KNOWLY_DOMAIN",
        "DATABASE_URL",
        "SUPABASE_URL",
        "KNOWLY_ENCRYPTION_KEY",
        "KNOWLY_PARSER_URL",
        "KNOWLY_PARSER_TOKEN",
    )
    for name in required:
        if not os.getenv(name):
            errors.append(name + " is required")
    if not (os.getenv("SUPABASE_SECRET_KEY") or os.getenv("SUPABASE_SERVICE_ROLE_KEY")):
        errors.append("SUPABASE_SECRET_KEY is required (legacy SERVICE_ROLE_KEY also supported)")
    if not (os.getenv("SUPABASE_PUBLISHABLE_KEY") or os.getenv("SUPABASE_ANON_KEY")):
        errors.append("SUPABASE_PUBLISHABLE_KEY is required")
    domain = os.getenv("KNOWLY_DOMAIN", "")
    if (
        not domain
        or any(c in domain for c in "/:@ \n\r")
        or domain.endswith((".example", ".invalid", ".test"))
        or "." not in domain
    ):
        errors.append("KNOWLY_DOMAIN must be your real DNS hostname")
    try:
        url = urlsplit(os.getenv("DATABASE_URL", ""))
        if url.scheme not in ("postgres", "postgresql") or not url.hostname or not url.username:
            raise ValueError()
        if parse_qs(url.query).get("sslmode", [""])[0] not in (
            "require",
            "verify-ca",
            "verify-full",
        ):
            errors.append("DATABASE_URL must require TLS (prefer verify-full with the project CA)")
    except ValueError:
        errors.append("DATABASE_URL must be a valid PostgreSQL URI")
    try:
        from cryptography.fernet import Fernet

        Fernet(os.getenv("KNOWLY_ENCRYPTION_KEY", "").encode())
    except ValueError:
        errors.append("KNOWLY_ENCRYPTION_KEY must be a valid persistent Fernet key")
    try:
        api = urlsplit(os.getenv("SUPABASE_URL", ""))
        if api.scheme != "https" or not api.hostname or api.username or api.password:
            raise ValueError()
    except ValueError:
        errors.append("SUPABASE_URL must be an HTTPS project origin")
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    print("Configuration fields validated (credential values omitted).")
    if not (os.getenv("GROQ_API_KEY") and os.getenv("GROQ_MODEL")):
        print("AI is not configured yet; chat replies require a provider and user permission.")
    if args.database:
        from app.db import db
        from app.schema_guard import check_erasure_schema

        try:
            with db(read_only=True, initialize=False) as c:
                installed = {
                    r["name"]
                    for r in c.execute("SELECT name FROM public.knowly_migrations").fetchall()
                }
                expected = {p.name for p in Path("supabase/migrations").glob("*.sql")}
                if not expected:
                    print("This build has no project migration files.", file=sys.stderr)
                    return 1
                missing = sorted(expected - installed)
                if missing:
                    print(
                        "Database is missing project migrations: " + ", ".join(missing),
                        file=sys.stderr,
                    )
                    return 1
                check_erasure_schema(c)
                if c.execute(
                    "SELECT count(*) AS n FROM pg_tables WHERE schemaname='public' AND NOT rowsecurity"
                ).fetchone()["n"]:
                    print("Database has public tables without RLS.", file=sys.stderr)
                    return 1
                if not c.execute(
                    "SELECT 1 FROM storage.buckets WHERE id='knowly-private' AND public=false AND file_size_limit=10485760"
                ).fetchone():
                    print("Private storage bucket is not configured.", file=sys.stderr)
                    return 1
                role = c.execute(
                    "SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user"
                ).fetchone()
                if role["rolsuper"] or role["rolbypassrls"]:
                    print(
                        "Privileged database role: suitable only for the controlled pilot until runtime isolation is finished."
                    )
            print("Read-only database readiness checks passed.")
        except Exception as error:
            print(
                "Database readiness failed (" + type(error).__name__ + "); no credentials printed.",
                file=sys.stderr,
            )
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
