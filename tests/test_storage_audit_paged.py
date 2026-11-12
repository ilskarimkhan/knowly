"""Paged storage scans are bounded, per-account and never authorize deletion."""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from app.documents import object_path
from app.storage_audit import parse_path
from app.storage_audit_paged import audit_paged
from app.storage_observation import compare, make_snapshot


class FakePostgres:
    postgres = True

    def __init__(self, user, paths, *, broken=False):
        self.user, self.paths, self.broken = user, sorted(paths), broken
        self.queries = []

    def execute(self, sql, args):
        self.queries.append((sql, args))
        outer = self

        class Rows:
            def fetchall(self):
                if "FROM documents" in sql or "FROM jobs" in sql:
                    return []
                _, prefix, cursor, limit = args
                paths = [
                    path for path in outer.paths if path.startswith(prefix[:-1]) and path > cursor
                ][:limit]
                if outer.broken and cursor and paths:
                    paths[0] = cursor
                stamp = datetime.fromtimestamp(1, timezone.utc)
                return [{"name": path, "created_at": stamp, "updated_at": stamp} for path in paths]

        return Rows()


class PagedStorageAudit(unittest.TestCase):
    def setUp(self):
        self.user, self.other = str(uuid4()), str(uuid4())
        self.paths = [object_path(self.user, str(uuid4()), "txt", str(uuid4())) for _ in range(7)]
        self.other_path = object_path(self.other, str(uuid4()), "txt", str(uuid4()))
        self.key = b"synthetic-key-for-test-only-1234"

    def test_supabase_scans_bounded_pages_and_excludes_other_accounts(self):
        c = FakePostgres(self.user, self.paths + [self.other_path])
        report, ids = audit_paged(
            c, self.user, "supabase", page_size=2, max_entries=8, now=200000, key=self.key
        )
        self.assertTrue(report["complete_within_limits"])
        self.assertTrue(report["snapshot_eligible"])
        self.assertEqual(report["counts"]["potential_unreferenced"], 7)
        self.assertEqual(len(ids), 7)
        self.assertEqual(report["pages_read"], 4)
        self.assertTrue(all(sql.startswith("SELECT ") for sql, _ in c.queries))
        self.assertNotIn(self.user, str(report))
        self.assertNotIn(self.other, str(report))

    def test_bound_or_broken_page_never_creates_snapshot(self):
        for c, maximum in (
            (FakePostgres(self.user, self.paths), 3),
            (FakePostgres(self.user, self.paths, broken=True), 10),
        ):
            with self.subTest(maximum=maximum):
                result, ids = audit_paged(
                    c,
                    self.user,
                    "supabase",
                    page_size=2,
                    max_entries=maximum,
                    now=200000,
                    key=self.key,
                )
                self.assertFalse(result["complete_within_limits"])
                self.assertEqual(result["counts"]["potential_unreferenced"], 0)
                self.assertIsNone(result["active_not_observed"])
                self.assertIsNone(ids)

    def test_insertion_before_cursor_is_explicitly_not_a_snapshot(self):
        new_path = object_path(
            self.user, "00000000-0000-0000-0000-000000000000", "txt", str(uuid4())
        )

        class Mutating(FakePostgres):
            def execute(self, sql, args):
                rows = super().execute(sql, args)
                if "storage.objects" not in sql or args[2] != "":
                    return rows
                owner = self

                class Changed:
                    def fetchall(self):
                        page = rows.fetchall()
                        owner.paths.append(new_path)
                        owner.paths.sort()
                        return page

                return Changed()

        c = Mutating(self.user, self.paths)
        report, _ = audit_paged(c, self.user, "supabase", page_size=2, now=200000)
        self.assertEqual(report["counts"]["potential_unreferenced"], 7)
        self.assertEqual(len(c.paths), 8)
        self.assertTrue(any("not an atomic snapshot" in value for value in report["warnings"]))
        self.assertTrue(any("between pages" in value for value in report["warnings"]))

    def test_unrecognized_path_or_missing_reference_disables_snapshot(self):
        invalid = self.user + "/not-a-document/unknown"
        c = FakePostgres(self.user, self.paths + [invalid])
        report, ids = audit_paged(
            c, self.user, "supabase", page_size=2, now=200000, key=self.key, include_paths=True
        )
        self.assertFalse(report["complete_within_limits"])
        self.assertEqual(report["counts"]["potential_unreferenced"], 0)
        self.assertGreater(report["counts"]["indeterminate"], 0)
        self.assertIsNone(ids)
        self.assertTrue(
            all(item["observation"] != "potential_unreferenced" for item in report["observations"])
        )

    def test_local_scan_streams_with_budget_and_rejects_symlink(self):
        class Empty:
            postgres = False

            def execute(self, sql, args):
                class Rows:
                    def fetchall(self):
                        return []

                return Rows()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for path in self.paths:
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"private")
            result, ids = audit_paged(
                Empty(), self.user, "local", root=root, max_entries=4, now=2000000000, key=self.key
            )
            self.assertFalse(result["complete_within_limits"])
            self.assertIsNone(ids)
            self.assertEqual(len(list(root.rglob("*.txt"))), 7)
            link = root / "link"
            try:
                link.symlink_to(root / self.user, target_is_directory=True)
            except OSError:
                self.skipTest("Creating symlinks requires additional platform permissions")
            with self.assertRaises(ValueError):
                audit_paged(Empty(), self.user, "local", root=link)

    def test_unknown_age_never_qualifies_as_candidate(self):
        class UnknownAge(FakePostgres):
            def execute(self, sql, args):
                rows = super().execute(sql, args)
                if "storage.objects" not in sql:
                    return rows

                class Unknown:
                    def fetchall(self):
                        return [{**row, "updated_at": None} for row in rows.fetchall()]

                return Unknown()

        result, ids = audit_paged(
            UnknownAge(self.user, self.paths),
            self.user,
            "supabase",
            page_size=3,
            now=200000,
            key=self.key,
        )
        self.assertEqual(result["counts"]["recent_or_unknown_age"], 7)
        self.assertEqual(ids, [])

    def test_validates_limits_before_fetching(self):
        c = FakePostgres(self.user, self.paths)
        for options in (
            {"page_size": 0},
            {"page_size": 1001},
            {"max_entries": 0},
            {"min_age": 86399},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                audit_paged(c, self.user, "supabase", **options)
        self.assertEqual(c.queries, [])

    def test_scan_timestamps_round_conservatively(self):
        with patch("app.storage_audit_paged.time.time", side_effect=[200000.9, 200001.1]):
            report, _ = audit_paged(FakePostgres(self.user, []), self.user, "supabase")
        self.assertEqual(report["scan_started"], 200000)
        self.assertEqual(report["scan_finished"], 200002)

    def test_observation_limit_prevents_incomplete_comparison_snapshot(self):
        with patch("app.storage_audit_paged.MAX_CANDIDATES", 2):
            report, fingerprints = audit_paged(
                FakePostgres(self.user, self.paths),
                self.user,
                "supabase",
                page_size=2,
                now=200000,
                key=self.key,
            )
        self.assertTrue(report["complete_within_limits"])
        self.assertEqual(report["counts"]["potential_unreferenced"], 7)
        self.assertFalse(report["snapshot_eligible"])
        self.assertIsNone(fingerprints)

    def test_new_document_reference_excludes_object_from_repeat_comparison(self):
        path = self.paths[0]
        document, kind, generation = parse_path(path, self.user)

        class WithDocument(FakePostgres):
            def execute(self, sql, args):
                if "FROM documents" not in sql:
                    return super().execute(sql, args)

                class Rows:
                    def fetchall(self):
                        return [
                            {
                                "id": document,
                                "kind": kind,
                                "generation": generation,
                                "pointer_kind": kind,
                            }
                        ]

                return Rows()

        first, first_ids = audit_paged(
            FakePostgres(self.user, [path]), self.user, "supabase", now=200000, key=self.key
        )
        second, second_ids = audit_paged(
            WithDocument(self.user, [path]), self.user, "supabase", now=300000, key=self.key
        )
        self.assertEqual(second["counts"]["active"], 1)
        a = make_snapshot(self.key, "a" * 64, first, first_ids)
        b = make_snapshot(self.key, "a" * 64, second, second_ids)
        self.assertEqual(compare(self.key, a, b)["same_potential_unreferenced"], 0)
