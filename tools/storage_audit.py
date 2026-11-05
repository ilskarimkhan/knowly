"""Read-only per-account storage observation; never deletes or schedules work."""

import argparse
import json
import os
import sys
from uuid import UUID


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, choices=("local", "supabase"))
    parser.add_argument("--user", required=True, help="Account UUID to inspect")
    parser.add_argument("--limit", type=int, default=10000, help="Maximum entries (1–50000)")
    parser.add_argument(
        "--min-age-hours", type=int, default=24, help="Minimum age, at least 24 hours"
    )
    parser.add_argument(
        "--include-paths", action="store_true", help="Include sensitive object paths"
    )
    args = parser.parse_args()
    try:
        user = str(UUID(args.user))
        if user != args.user or not 1 <= args.limit <= 50000 or args.min_age_hours < 24:
            raise ValueError("Invalid scope or bounds")
        if args.source == "supabase" and (
            os.getenv("KNOWLY_NODE_ROLE") != "server"
            or not os.getenv("DATABASE_URL")
            or os.getenv("KNOWLY_STORAGE") != "supabase"
        ):
            raise ValueError("Supabase metadata requires explicit server configuration")
        from app.db import db
        from app.storage_audit import audit

        with db(read_only=True, initialize=False) as c:
            result = audit(
                c,
                user,
                args.source,
                root=os.getenv("KNOWLY_FILE_ROOT", "work/files"),
                limit=args.limit,
                min_age=args.min_age_hours * 3600,
                include_paths=args.include_paths,
            )
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as error:
        print("Storage observation failed (" + type(error).__name__ + ")", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
