"""The performance probe must never open a configured application database."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tools import review_queue_probe


class ReviewQueueProbe(unittest.TestCase):
    def test_uses_disposable_database_and_walks_multiple_pages(self):
        with tempfile.TemporaryDirectory() as folder:
            configured = Path(folder) / "do-not-touch.db"
            configured.write_text("sentinel", encoding="utf-8")
            output = io.StringIO()
            with (
                patch.dict(
                    os.environ,
                    {"KNOWLY_DB": str(configured), "DATABASE_URL": "not-a-test-database"},
                ),
                patch("sys.argv", ["review_queue_probe", "--cards", "501"]),
                redirect_stdout(output),
            ):
                review_queue_probe.main()
            result = json.loads(output.getvalue())
            self.assertEqual(configured.read_text(encoding="utf-8"), "sentinel")
            self.assertEqual(result["backend"], "temporary-sqlite")
            self.assertEqual(result["pages"], 2)
            self.assertEqual(result["blocked_total_sql_statements"], 3)
            self.assertEqual(result["blocked_listing_sql_statements"], 1)


if __name__ == "__main__":
    unittest.main()
