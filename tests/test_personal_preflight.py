"""Preflight detects missing prerequisites without touching the vault contents."""

import os
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from tools.personal_preflight import report


class PersonalPreflight(unittest.TestCase):
    @patch("app.personal_telegram.OSVault")
    @patch("tools.personal_preflight.importlib.util.find_spec", return_value=object())
    def test_does_not_read_or_write_credentials(self, find, vault):
        with patch.dict(
            os.environ,
            {
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_PERSONAL_QR_EXPERIMENT": "1",
            },
            clear=True,
        ):
            result = report()
        self.assertEqual(result["vault"], "recognized_backend_not_tested")
        self.assertFalse(result["credential_storage_tested"])
        self.assertFalse(result["network_contacted"])
        vault.return_value.load.assert_not_called()
        vault.return_value.save.assert_not_called()
        vault.return_value.delete.assert_not_called()

    @patch("app.personal_telegram.OSVault", side_effect=HTTPException(503))
    @patch("tools.personal_preflight.importlib.util.find_spec", return_value=object())
    def test_unsupported_vault_is_explicit(self, find, vault):
        self.assertEqual(report()["vault"], "unsupported_or_unavailable")
