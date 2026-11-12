"""Signed observations are private, scoped and never become deletion authority."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from app.db import db
from app.documents import object_path
from app.storage_audit_paged import fingerprint
from app.storage_observation import (
    canonical,
    compare,
    create_key,
    exclusive_write,
    make_snapshot,
    read_key,
    read_snapshot,
    scope_id,
)


class StorageObservation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.key_path = self.root / "comparison.key"
        create_key(self.key_path)
        self.key = read_key(self.key_path)
        self.user = str(uuid4())
        self.path = object_path(self.user, str(uuid4()), "txt", str(uuid4()))
        self.scope = scope_id(self.key, "local", self.user, "private-db", "/private/files")

    def snapshot(self, started, fingerprints, scope=None, age=86400):
        return make_snapshot(
            self.key,
            scope or self.scope,
            {
                "snapshot_eligible": True,
                "scan_started": started,
                "scan_finished": started + 10,
                "minimum_age_seconds": age,
            },
            sorted(fingerprints),
        )

    def test_compare_requires_same_scope_time_and_unchanged_version(self):
        same = fingerprint(self.key, self.path, 1)
        changed = fingerprint(self.key, self.path, 2)
        first = self.snapshot(100000, [same])
        second = self.snapshot(200000, [same, changed])
        result = compare(self.key, first, second)
        self.assertEqual(result["same_potential_unreferenced"], 1)
        self.assertIn("not proof", result["warning"])
        with self.assertRaises(ValueError):
            compare(self.key, first, self.snapshot(100100, [same]))
        with self.assertRaises(ValueError):
            compare(self.key, first, self.snapshot(200000, [same], scope="f" * 64))
        with self.assertRaises(ValueError):
            compare(self.key, first, self.snapshot(200000, [same], age=172800))

    def test_tampering_wrong_key_and_incomplete_observation_are_rejected(self):
        token = fingerprint(self.key, self.path, 1)
        snap = self.snapshot(100000, [token])
        other = self.snapshot(200000, [token])
        with self.assertRaises(ValueError):
            compare(self.key, {**snap, "fingerprints": []}, other)
        with self.assertRaises(ValueError):
            compare(b"x" * 32, snap, other)
        with self.assertRaises(ValueError):
            make_snapshot(self.key, self.scope, {"snapshot_eligible": False}, None)
        data = canonical(snap).decode()
        self.assertNotIn(self.user, data)
        self.assertNotIn(self.path, data)
        self.assertNotIn("private-db", data)

    def test_key_and_snapshot_never_overwrite_and_reject_symlinks(self):
        with self.assertRaises(FileExistsError):
            create_key(self.key_path)
        snap = self.snapshot(100000, [])
        path = self.root / "first.json"
        exclusive_write(path, canonical(snap))
        self.assertEqual(read_snapshot(self.key, path), snap)
        with self.assertRaises(FileExistsError):
            exclusive_write(path, b"overwrite")
        self.assertEqual(read_snapshot(self.key, path), snap)
        link = self.root / "link"
        try:
            link.symlink_to(self.key_path)
        except OSError:
            self.skipTest("Creating symlinks requires additional platform permissions")
        with self.assertRaises(ValueError):
            read_key(link)
        if os.name != "nt":
            self.key_path.chmod(0o644)
            with self.assertRaises(ValueError):
                read_key(self.key_path)

    def test_scope_changes_with_account_and_storage_configuration(self):
        self.assertNotEqual(
            self.scope, scope_id(self.key, "local", str(uuid4()), "private-db", "/private/files")
        )
        self.assertNotEqual(
            self.scope, scope_id(self.key, "local", self.user, "other-db", "/private/files")
        )
        self.assertNotEqual(
            self.scope, scope_id(self.key, "local", self.user, "private-db", "/other/files")
        )

    @unittest.skipUnless(hasattr(os, "mkfifo"), "Named pipes unavailable")
    def test_key_and_snapshot_reject_named_pipes_without_blocking(self):
        pipe = self.root / "pipe"
        os.mkfifo(pipe, 0o600)
        with self.assertRaises(ValueError):
            read_key(pipe)
        with self.assertRaises(ValueError):
            read_snapshot(self.key, pipe)

    def test_end_to_end_cli_creates_only_explicit_anonymous_files_and_compares_offline(self):
        from tools.storage_audit import main as audit_main
        from tools.storage_compare import main as compare_main

        root, database = self.root / "files", self.root / "database"
        target = root / self.path
        target.parent.mkdir(parents=True)
        target.write_bytes(b"private original")
        env = {
            "KNOWLY_NODE_ROLE": "device",
            "KNOWLY_DB": str(database),
            "KNOWLY_FILE_ROOT": str(root),
        }
        first, second = self.root / "one.json", self.root / "two.json"
        with patch.dict(os.environ, env, clear=True):
            with db(write=True):
                pass
            for output, clock in ((first, 2000000000), (second, 2000100000)):
                args = [
                    "audit",
                    "--source",
                    "local",
                    "--user",
                    self.user,
                    "--paged",
                    "--comparison-key-file",
                    str(self.key_path),
                    "--save-observation",
                    str(output),
                ]
                out = io.StringIO()
                with (
                    patch("sys.argv", args),
                    patch("app.storage_audit_paged.time.time", return_value=clock),
                    redirect_stdout(out),
                ):
                    self.assertEqual(audit_main(), 0)
                self.assertTrue(json.loads(out.getvalue())["observation_saved"])
                self.assertNotIn(self.user, out.getvalue())
                self.assertNotIn(self.user, output.read_text())
                self.assertNotIn("private original", output.read_text())
            out = io.StringIO()
            with (
                patch(
                    "sys.argv",
                    [
                        "compare",
                        "--compare",
                        str(first),
                        str(second),
                        "--key-file",
                        str(self.key_path),
                    ],
                ),
                patch("app.db.db") as connection,
                redirect_stdout(out),
            ):
                self.assertEqual(compare_main(), 0)
            connection.assert_not_called()
            self.assertEqual(json.loads(out.getvalue())["same_potential_unreferenced"], 1)
            err = io.StringIO()
            out = io.StringIO()
            with (
                patch(
                    "sys.argv",
                    [
                        "audit",
                        "--source",
                        "local",
                        "--user",
                        self.user,
                        "--paged",
                        "--max-entries",
                        "1",
                        "--comparison-key-file",
                        str(self.key_path),
                        "--save-observation",
                        str(self.root / "incomplete.json"),
                    ],
                ),
                redirect_stderr(err),
                redirect_stdout(out),
            ):
                self.assertEqual(audit_main(), 1)
            self.assertFalse((self.root / "incomplete.json").exists())
        self.assertEqual(target.read_bytes(), b"private original")
