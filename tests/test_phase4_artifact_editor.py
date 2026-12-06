"""Phase 4 tests: Unified ArtifactStore persistence across generators and Dirty-Node Surgical Editor."""

from __future__ import annotations

import io
import os
import tempfile
import unittest
from pathlib import Path

import pptx

from app import (
    agentic_engine,
    artifact_editor,
    artifact_store,
    brain_orchestrator,
    reflex_gate,
    session_context,
)


class EditRoutingDisambiguationTests(unittest.TestCase):
    def test_surgical_edit_routing_and_non_interference(self) -> None:
        self.assertEqual(
            reflex_gate.extract_deterministic_intent("Переделай 3-й слайд: добавь примеры").intent,
            reflex_gate.IntentType.EDIT_ARTIFACT,
        )
        self.assertEqual(
            reflex_gate.extract_deterministic_intent("Пересними вторую сцену").intent,
            reflex_gate.IntentType.EDIT_ARTIFACT,
        )
        self.assertEqual(
            reflex_gate.extract_deterministic_intent("Смени голос на женский").intent,
            reflex_gate.IntentType.EDIT_ARTIFACT,
        )
        self.assertEqual(
            reflex_gate.extract_deterministic_intent("Сократи конспект").intent,
            reflex_gate.IntentType.EDIT_ARTIFACT,
        )
        self.assertEqual(
            reflex_gate.extract_deterministic_intent("Верни версию 1").intent,
            reflex_gate.IntentType.EDIT_ARTIFACT,
        )
        self.assertEqual(
            reflex_gate.extract_deterministic_intent("Покажи историю версий").intent,
            reflex_gate.IntentType.EDIT_ARTIFACT,
        )
        self.assertEqual(
            reflex_gate.extract_deterministic_intent("Перекрась поезд в красный").intent,
            reflex_gate.IntentType.MODIFY_VISUAL,
        )
        self.assertEqual(
            reflex_gate.extract_deterministic_intent("Сделай презентацию по физике").intent,
            reflex_gate.IntentType.STUDY_ARTIFACT,
        )

    def test_ordinal_parser(self) -> None:
        self.assertEqual(artifact_editor.parse_ordinal_index("Переделай 3-й слайд", 6), 2)
        self.assertEqual(artifact_editor.parse_ordinal_index("Пересними вторую сцену", 5), 1)
        self.assertEqual(artifact_editor.parse_ordinal_index("Измени последний слайд", 4), 3)
        self.assertIsNone(artifact_editor.parse_ordinal_index("Удали 10-й слайд", 4))


class Phase4ArtifactEditorE2ETests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_env = {
            "KNOWLY_DB": os.environ.get("KNOWLY_DB"),
            "KNOWLY_ARTIFACTS_DIR": os.environ.get("KNOWLY_ARTIFACTS_DIR"),
            "KNOWLY_OFFLINE": os.environ.get("KNOWLY_OFFLINE"),
            "KNOWLY_DISABLE_PLAYWRIGHT_VIDEO": os.environ.get("KNOWLY_DISABLE_PLAYWRIGHT_VIDEO"),
        }
        os.environ["KNOWLY_DB"] = str(Path(self._tmp.name) / "knowly_p4.db")
        os.environ["KNOWLY_ARTIFACTS_DIR"] = str(Path(self._tmp.name) / "artifacts")
        os.environ["KNOWLY_OFFLINE"] = "1"
        os.environ["KNOWLY_DISABLE_PLAYWRIGHT_VIDEO"] = "1"
        session_context.clear_session_cache()

    def tearDown(self) -> None:
        session_context.clear_session_cache()
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    async def test_presentation_surgical_slide_edit_rollback_and_history(self) -> None:
        engine = agentic_engine.get_default_engine()
        self.assertIn("edit_artifact", engine._tools)

        res1 = await brain_orchestrator.process_user_request(
            text="Сделай презентацию про фотосинтез в pptx",
            user_id="u_pptx",
        )
        self.assertEqual(res1.format, "pptx")
        self.assertIsNotNone(res1.file_bytes)
        art_id = res1.metadata.get("artifact_id", "")
        self.assertTrue(art_id.startswith("art_"))

        stored1 = artifact_store.get_artifact(art_id, user_id="u_pptx")
        self.assertIsNotNone(stored1)
        self.assertEqual(stored1.artifact_type, "presentation")
        self.assertEqual(stored1.current_version, 1)

        # Edit ONLY 2nd slide
        res2 = await brain_orchestrator.process_user_request(
            text="Переделай 2-й слайд: добавь практический пример с хлоропластами",
            user_id="u_pptx",
        )
        self.assertEqual(res2.action_type, "edit_artifact")
        self.assertEqual(res2.format, "pptx")
        self.assertEqual(res2.metadata["version_num"], 2)
        self.assertTrue(res2.metadata.get("reused_nodes"))
        self.assertIn("slide:1", res2.metadata.get("dirty_nodes", []))
        self.assertIn("slide:0", res2.metadata.get("reused_nodes", []))
        self.assertIsNotNone(res2.file_bytes)
        prs = pptx.Presentation(io.BytesIO(res2.file_bytes))
        self.assertGreaterEqual(len(prs.slides), 2)

        # Rollback to v1 -> creates v3
        res3 = await brain_orchestrator.process_user_request(
            text="Верни версию 1",
            user_id="u_pptx",
        )
        self.assertEqual(res3.action_type, "edit_artifact")
        self.assertEqual(res3.metadata["version_num"], 3)

        # Version history check
        hist = await brain_orchestrator.process_user_request(
            text="Покажи историю версий",
            user_id="u_pptx",
        )
        self.assertEqual(hist.action_type, "edit_artifact")
        self.assertIn("v1", hist.text)
        self.assertIn("v2", hist.text)
        self.assertIn("v3", hist.text)

    async def test_document_docx_shorten_edit(self) -> None:
        res1 = await brain_orchestrator.process_user_request(
            text="Сделай конспект про структуру ДНК в docx",
            user_id="u_docx",
        )
        self.assertEqual(res1.format, "docx")
        art_id = res1.metadata.get("artifact_id", "")
        self.assertTrue(art_id.startswith("art_"))
        stored = artifact_store.get_artifact(art_id, user_id="u_docx")
        self.assertIsNotNone(stored)
        self.assertEqual(stored.artifact_type, "document")

        res2 = await brain_orchestrator.process_user_request(
            text="Сократи конспект",
            user_id="u_docx",
        )
        self.assertEqual(res2.action_type, "edit_artifact")
        self.assertEqual(res2.format, "docx")
        self.assertEqual(res2.metadata["version_num"], 2)
        self.assertIsNotNone(res2.file_bytes)
        self.assertGreater(len(res2.file_bytes), 2000)

    async def test_video_scene_reshoot_and_voice_change_dirty_nodes(self) -> None:
        res1 = await brain_orchestrator.process_user_request(
            text="Сделай короткое обучающее видео про круговорот воды в природе",
            user_id="u_vid",
        )
        self.assertEqual(res1.action_type, "generate_video")
        art_id = res1.metadata["artifact_id"]

        # Reshoot ONLY scene 2 -> scene 1 and 3 reused
        res2 = await brain_orchestrator.process_user_request(
            text="Пересними вторую сцену: расскажи про испарение и конденсацию пара",
            user_id="u_vid",
        )
        self.assertEqual(res2.action_type, "edit_artifact")
        self.assertEqual(res2.format, "mp4")
        self.assertEqual(res2.metadata["version_num"], 2)
        reused = res2.metadata.get("reused_nodes", [])
        self.assertIn("audio:s1", reused)
        self.assertIn("visual:s1", reused)
        self.assertIn("audio:s3", reused)
        self.assertIn("visual:s3", reused)
        self.assertNotIn("audio:s2", reused)
        self.assertNotIn("visual:s2", reused)

        # Switch voice across video -> v3
        res3 = await brain_orchestrator.process_user_request(
            text="Смени голос на женский",
            user_id="u_vid",
        )
        self.assertEqual(res3.action_type, "edit_artifact")
        self.assertEqual(res3.format, "mp4")
        self.assertEqual(res3.metadata["version_num"], 3)
        stored_v3 = artifact_store.get_artifact(art_id, user_id="u_vid", version_num=3)
        self.assertIsNotNone(stored_v3)
        self.assertEqual(stored_v3.latest_version.spec["voice"], "ru-RU-SvetlanaNeural")


if __name__ == "__main__":
    unittest.main()
