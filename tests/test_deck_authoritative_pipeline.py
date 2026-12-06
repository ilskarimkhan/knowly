import asyncio
import io
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pptx
from dotenv import load_dotenv
from PIL import Image

load_dotenv()


def _make_sample_png_bytes() -> bytes:
    raw = bytes(((i * 37) ^ (i // 7) ^ ((i // 193) * 53)) & 0xFF for i in range(96 * 96 * 3))
    img = Image.frombytes("RGB", (96, 96), raw)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestDeckAuthoritativePipeline(unittest.TestCase):
    def test_fetch_presentation_image_asset_cascade(self):
        from app.presentation_generator import fetch_presentation_image_asset

        png_bytes = _make_sample_png_bytes()
        mock_search = AsyncMock(return_value=[SimpleNamespace(png_bytes=png_bytes)])

        with (
            patch.dict(os.environ, {"KNOWLY_OFFLINE": "0"}),
            patch("app.media_orchestrator.search_verified_images", mock_search),
        ):
            # Physics asset
            img_bytes = asyncio.run(
                fetch_presentation_image_asset("Квантовая физика", subject="Физика")
            )
            self.assertGreater(len(img_bytes), 1024, "Physics image asset should be downloaded")

            # Psychology asset
            img_bytes_psych = asyncio.run(
                fetch_presentation_image_asset("Как фокусироваться", subject="Психология")
            )
            self.assertGreater(
                len(img_bytes_psych),
                1024,
                "Psychology image asset should be downloaded via cascade",
            )

        self.assertEqual(mock_search.await_count, 2)
        first_queries = mock_search.await_args_list[0].args[0]
        second_queries = mock_search.await_args_list[1].args[0]
        self.assertTrue(any("Физика" in q for q in first_queries))
        self.assertTrue(any("Психология" in q for q in second_queries))

    def test_authoritative_deck_uniqueness(self):
        from app.agentic_engine import GenerateStudyArtifactTool

        tool = GenerateStudyArtifactTool()
        status_updates = []

        async def _mock_status(txt: str):
            status_updates.append(txt)

        # Run for Physics
        res_phys = asyncio.run(
            tool.execute(
                {"topic": "Квантовая физика", "format": "pptx", "subject": "Физика"},
                user_id="test_user_unique_1",
                on_status=_mock_status,
            )
        )
        self.assertIsNotNone(res_phys.file_bytes)
        self.assertTrue(res_phys.filename.endswith(".pptx"))

        # Verify status updates were emitted
        self.assertGreater(len(status_updates), 0, "on_status should have been called")

        # Open PPTX in memory
        prs_phys = pptx.Presentation(io.BytesIO(res_phys.file_bytes))
        self.assertGreaterEqual(len(prs_phys.slides), 5)

        # Run for Focus topic
        res_focus = asyncio.run(
            tool.execute(
                {"topic": "Как фокусироваться", "format": "pptx", "subject": "Психология"},
                user_id="test_user_unique_2",
            )
        )
        self.assertIsNotNone(res_focus.file_bytes)
        self.assertTrue(res_focus.filename.endswith(".pptx"))

        prs_focus = pptx.Presentation(io.BytesIO(res_focus.file_bytes))
        self.assertGreaterEqual(len(prs_focus.slides), 5)

        # Ensure filenames and titles are completely distinct
        self.assertNotEqual(res_phys.filename, res_focus.filename)
        self.assertIn("kvantovaya", res_phys.filename.lower())
        self.assertIn("fokusir", res_focus.filename.lower())


if __name__ == "__main__":
    unittest.main()
