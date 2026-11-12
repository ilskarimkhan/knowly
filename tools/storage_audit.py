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
    parser.add_argument("--paged", action="store_true", help="Stream a bounded multi-page scan")
    parser.add_argument("--page-size", type=int, default=500)
    parser.add_argument("--max-entries", type=int, default=100000)
    parser.add_argument(
        "--comparison-key-file", help="Private key for a signed anonymous observation"
    )
    parser.add_argument("--save-observation", help="Create a new signed observation file")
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

        if bool(args.save_observation) != bool(args.comparison_key_file) or (
            args.save_observation and not args.paged
        ):
            raise ValueError("Signed observations require a key and paged scan")
        key = None
        if args.save_observation:
            from app.storage_observation import read_key

            key = read_key(args.comparison_key_file)
        with db(read_only=True, initialize=False) as c:
            root = os.getenv("KNOWLY_FILE_ROOT", "work/files")
            if args.paged:
                from app.storage_audit_paged import audit_paged

                result, fingerprints = audit_paged(
                    c,
                    user,
                    args.source,
                    root=root,
                    reference_limit=args.limit,
                    max_entries=args.max_entries,
                    page_size=args.page_size,
                    min_age=args.min_age_hours * 3600,
                    include_paths=args.include_paths,
                    key=key,
                )
            else:
                result = audit(
                    c,
                    user,
                    args.source,
                    root=root,
                    limit=args.limit,
                    min_age=args.min_age_hours * 3600,
                    include_paths=args.include_paths,
                )
        if args.save_observation:
            from app.storage_observation import canonical, exclusive_write, make_snapshot, scope_id

            if not result["snapshot_eligible"]:
                result["observation_saved"] = False
                print(json.dumps(result, ensure_ascii=False, indent=2))
                print(
                    "Observation not saved: scan incomplete or a limit was reached", file=sys.stderr
                )
                return 1
            url = os.getenv("DATABASE_URL") if os.getenv("KNOWLY_NODE_ROLE") == "server" else None
            database = (
                "postgres:" + url
                if url
                else "sqlite:" + os.path.abspath(os.getenv("KNOWLY_DB", "work/knowly.db"))
            )
            storage = (
                "storage.objects/knowly-private"
                if args.source == "supabase"
                else os.path.abspath(root)
            )
            scope = scope_id(key, args.source, user, database, storage)
            snapshot = make_snapshot(key, scope, result, fingerprints)
            exclusive_write(args.save_observation, canonical(snapshot) + b"\n")
            result["observation_saved"] = True
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as error:
        print("Storage observation failed (" + type(error).__name__ + ")", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
