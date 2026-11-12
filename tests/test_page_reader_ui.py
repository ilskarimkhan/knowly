"""The page permission explains the recipient and requires explicit confirmation."""

import json
import subprocess
import unittest

from app.miniapp_shell import render
from tests.test_web_search_ui import HARNESS, NODE


@unittest.skipUnless(NODE, "Node.js is not installed")
class PageReaderUI(unittest.TestCase):
    def test_page_consent_is_explicit(self):
        html = render("synthetic")
        source = html.split("function pageReadConsent(cfg){", 1)[1].split(
            "\nfunction voiceReplySettings(", 1
        )[0]
        harness = HARNESS.replace("includes('Brave')", "includes('Сайт')").replace(
            "/settings/web-search-consent", "/settings/page-read-consent"
        )
        result = subprocess.run(
            [NODE, "-e", harness],
            input=json.dumps({"source": "function pageReadConsent(cfg){" + source}),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ok")
