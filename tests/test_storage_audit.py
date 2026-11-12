"""Storage observations must remain read-only and conservative under uncertainty."""

import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from app.db import db
from app.documents import activate_original, object_path
from app.service import enqueue
from app.storage_audit import audit, local_objects


class StorageAudit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "files"
        self.root.mkdir()
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_DB": self.tmp.name + "/db",
                "KNOWLY_FILE_ROOT": str(self.root),
            },
            clear=True,
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.user, self.other = str(uuid4()), str(uuid4())
        self.document, self.generation = str(uuid4()), str(uuid4())
        self.pending_doc, self.pending_gen = str(uuid4()), str(uuid4())
        self.orphan_doc, self.orphan_gen = str(uuid4()), str(uuid4())
        self.recent_doc, self.recent_gen = str(uuid4()), str(uuid4())
        self.legacy_doc = str(uuid4())
        self.active = object_path(self.user, self.document, "txt", self.generation)
        self.pending = object_path(self.user, self.pending_doc, "txt", self.pending_gen)
        self.orphan = object_path(self.user, self.orphan_doc, "txt", self.orphan_gen)
        self.recent = object_path(self.user, self.recent_doc, "txt", self.recent_gen)
        self.legacy = object_path(self.user, self.legacy_doc, "txt")
        with db(write=True) as c:
            for user in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (user, hashlib.sha256(user.encode()).hexdigest()),
                )
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (self.document, self.user, "private filename", "txt", "{}", "private content"),
            )
            activate_original(c, self.user, self.document, "txt", self.generation)
            enqueue(
                c,
                self.user,
                "delete_original",
                {"document_id": self.pending_doc, "kind": "txt", "generation": self.pending_gen},
                "synthetic-pending",
            )

    def report(self, objects, **options):
        with (
            db(read_only=True, initialize=False) as c,
            patch("app.storage_audit.local_objects", return_value=(objects, True, 0)),
        ):
            return audit(c, self.user, "local", root=self.root, now=200000, **options)

    def test_classifies_only_old_versioned_unreferenced_objects(self):
        result = self.report(
            [
                (self.active, 1),
                (self.pending, 1),
                (self.orphan, 1),
                (self.legacy, 1),
                (self.recent, 199999),
            ]
        )
        self.assertEqual(result["counts"]["active"], 1)
        self.assertEqual(result["counts"]["pending_cleanup"], 1)
        self.assertEqual(result["counts"]["potential_unreferenced"], 1)
        self.assertEqual(result["counts"]["legacy_unverified"], 1)
        self.assertEqual(result["counts"]["recent_or_unknown_age"], 1)
        self.assertEqual(result["active_not_observed"], 0)
        encoded = json.dumps(result)
        for secret in (self.user, self.document, "private filename", "private content"):
            self.assertNotIn(secret, encoded)
        self.assertNotIn("observations", result)

    def test_paths_require_explicit_opt_in_and_missing_is_observation_only(self):
        result = self.report([(self.orphan, 1)], include_paths=True)
        self.assertEqual(result["active_not_observed"], 1)
        self.assertEqual(result["active_paths_not_observed"], [self.active])
        self.assertEqual(
            result["observations"], [{"path": self.orphan, "observation": "potential_unreferenced"}]
        )
        self.assertIn("not a deletion list", result["warnings"][0])

    def test_pending_running_and_failed_cleanup_are_all_protected(self):
        for status in ("pending", "running", "failed"):
            with self.subTest(status=status), db(write=True) as c:
                c.execute("UPDATE jobs SET status=? WHERE user_id=?", (status, self.user))
            result = self.report([(self.pending, 1)])
            self.assertEqual(result["counts"]["pending_cleanup"], 1)
            self.assertEqual(result["counts"]["potential_unreferenced"], 0)

    def test_malformed_jobs_or_truncation_prevent_candidates_and_missing_claims(self):
        with db(write=True) as c:
            c.execute("UPDATE jobs SET payload='{}' WHERE user_id=?", (self.user,))
        result = self.report([(self.orphan, 1)], include_paths=True)
        self.assertFalse(result["complete_within_limits"])
        self.assertEqual(result["reference_metadata_errors"], 1)
        self.assertEqual(result["counts"]["indeterminate"], 1)
        self.assertIsNone(result["active_not_observed"])
        with (
            db(read_only=True, initialize=False) as c,
            patch("app.storage_audit.local_objects", return_value=([(self.orphan, 1)], False, 0)),
        ):
            result = audit(c, self.user, "local", root=self.root, now=200000)
        self.assertEqual(result["counts"]["potential_unreferenced"], 0)
        self.assertIsNone(result["active_not_observed"])

    def test_unknown_path_makes_entire_observation_incomplete(self):
        result = self.report([(self.orphan, 1), (self.user + "/unknown/file", 1)])
        self.assertFalse(result["complete_within_limits"])
        self.assertEqual(result["counts"]["unrecognized"], 1)
        self.assertEqual(result["counts"]["indeterminate"], 1)

    def test_reference_limit_and_pointer_mismatch_fail_closed(self):
        with db(write=True) as c:
            extra = str(uuid4())
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (extra, self.user, "x", "txt", "{}", ""),
            )
        result = self.report([(self.orphan, 1)], limit=1)
        self.assertFalse(result["complete_within_limits"])
        self.assertEqual(result["counts"]["indeterminate"], 1)
        with db(write=True) as c:
            c.execute(
                "UPDATE document_originals SET kind='pdf' WHERE document_id=?", (self.document,)
            )
        result = self.report([(self.orphan, 1)])
        self.assertEqual(result["reference_metadata_errors"], 1)
        self.assertEqual(result["counts"]["indeterminate"], 1)

    def test_oversized_job_payload_is_not_returned_as_metadata(self):
        with db(write=True) as c:
            c.execute("UPDATE jobs SET payload=? WHERE user_id=?", ("sensitive" * 10000, self.user))
        result = self.report([(self.orphan, 1)])
        self.assertEqual(result["reference_metadata_errors"], 1)
        self.assertEqual(result["counts"]["indeterminate"], 1)
        self.assertNotIn("sensitive", json.dumps(result))

    def test_real_local_scan_never_reads_content_or_follows_symlinks(self):
        active_path = self.root / self.active
        active_path.parent.mkdir(parents=True)
        active_path.write_bytes(b"private content")
        foreign_path = self.root / self.other / str(uuid4())
        foreign_path.mkdir(parents=True)
        (foreign_path / "original.txt").write_bytes(b"foreign")
        try:
            (active_path.parent / "link.txt").symlink_to(foreign_path / "original.txt")
        except OSError:
            self.skipTest("Creating symlinks requires additional platform permissions")
        before = active_path.read_bytes()
        with db(read_only=True, initialize=False) as c:
            result = audit(c, self.user, "local", root=self.root)
        self.assertFalse(result["complete_within_limits"])
        self.assertEqual(result["counts"]["active"], 1)
        self.assertGreater(result["uninspected_entries"], 0)
        self.assertEqual(active_path.read_bytes(), before)
        self.assertTrue((active_path.parent / "link.txt").is_symlink())
        self.assertEqual((foreign_path / "original.txt").read_bytes(), b"foreign")

    def test_entry_limit_and_symlinked_root_are_fail_closed(self):
        doc = self.root / self.user / self.document
        doc.mkdir(parents=True)
        (doc / "original.txt").write_bytes(b"a")
        objects, complete, _ = local_objects(self.root, self.user, 1)
        self.assertFalse(complete)
        self.assertEqual(objects, [])
        link = Path(self.tmp.name) / "root-link"
        try:
            link.symlink_to(self.root, target_is_directory=True)
        except OSError:
            self.skipTest("Creating symlinks requires additional platform permissions")
        with self.assertRaises(ValueError):
            local_objects(link, self.user, 100)

    def test_cli_missing_database_does_not_create_it_or_print_secrets(self):
        from tools.storage_audit import main

        missing = Path(self.tmp.name) / "missing.db"
        out, err = io.StringIO(), io.StringIO()
        with (
            patch.dict(os.environ, {"KNOWLY_DB": str(missing)}),
            patch("sys.argv", ["audit", "--source", "local", "--user", self.user]),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            self.assertEqual(main(), 1)
        self.assertFalse(missing.exists())
        self.assertNotIn(self.user, out.getvalue() + err.getvalue())

    def test_cli_scans_only_selected_account_without_printing_private_data(self):
        from tools.storage_audit import main

        path = self.root / self.active
        path.parent.mkdir(parents=True)
        path.write_bytes(b"private content")
        out = io.StringIO()
        with (
            patch("sys.argv", ["audit", "--source", "local", "--user", self.user]),
            redirect_stdout(out),
        ):
            self.assertEqual(main(), 0)
        result = json.loads(out.getvalue())
        self.assertEqual(result["counts"]["active"], 1)
        self.assertNotIn(self.user, out.getvalue())
        self.assertNotIn("private content", out.getvalue())
        self.assertEqual(path.read_bytes(), b"private content")

    def test_supabase_metadata_requires_postgres_and_reports_visibility_limit(self):
        with db(read_only=True, initialize=False) as c, self.assertRaises(ValueError):
            audit(c, self.user, "supabase")

        calls = []

        class FakePostgres:
            postgres = True

            def execute(self, sql, args):
                calls.append((sql, args))

                class Rows:
                    def fetchall(self):
                        if "FROM documents" in sql or "FROM jobs" in sql:
                            return []
                        return [
                            {
                                "name": path,
                                "created_at": datetime(2020, 1, 1, tzinfo=timezone.utc),
                                "updated_at": datetime(2020, 1, 1, tzinfo=timezone.utc),
                            }
                        ]

                return Rows()

        path = self.orphan
        result = audit(FakePostgres(), self.user, "supabase", now=2000000000)
        self.assertEqual(result["counts"]["potential_unreferenced"], 1)
        self.assertTrue(any("RLS" in warning for warning in result["warnings"]))
        self.assertTrue(all(sql.startswith("SELECT ") for sql, _ in calls))
        self.assertEqual(calls[-1][1][1], self.user + "/%")

    def test_supabase_cli_requires_explicit_configuration(self):
        from tools.storage_audit import main

        err = io.StringIO()
        with (
            patch("sys.argv", ["audit", "--source", "supabase", "--user", self.user]),
            patch("app.db.db") as connection,
            redirect_stderr(err),
        ):
            self.assertEqual(main(), 1)
        connection.assert_not_called()
        self.assertNotIn(self.user, err.getvalue())
