"""Phase 1 tests: ArtifactStore versioning, timed TTS subtitles, and FFmpeg assembly."""

from __future__ import annotations

import math
import os
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from app import artifact_store, ffmpeg_engine, session_context, voice_tts


def _write_sine_wav(
    path: Path,
    *,
    duration_sec: float = 0.7,
    freq_hz: float = 440.0,
    sample_rate: int = 44100,
    amplitude: float = 0.25,
) -> None:
    n_frames = max(1, int(sample_rate * duration_sec))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_frames):
            val = int(
                amplitude * 32767.0 * math.sin(2.0 * math.pi * freq_hz * (float(i) / sample_rate))
            )
            frames.extend(struct.pack("<h", max(-32768, min(32767, val))))
        wf.writeframes(bytes(frames))


class ArtifactStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_env = {
            "KNOWLY_DB": os.environ.get("KNOWLY_DB"),
            "KNOWLY_ARTIFACTS_DIR": os.environ.get("KNOWLY_ARTIFACTS_DIR"),
            "KNOWLY_OFFLINE": os.environ.get("KNOWLY_OFFLINE"),
        }
        os.environ["KNOWLY_DB"] = str(Path(self._tmp.name) / "knowly_test.db")
        os.environ["KNOWLY_ARTIFACTS_DIR"] = str(Path(self._tmp.name) / "artifacts")
        os.environ["KNOWLY_OFFLINE"] = "1"
        session_context.clear_session_cache()

    def tearDown(self) -> None:
        session_context.clear_session_cache()
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def test_create_append_get_list_ownership_and_rollback(self) -> None:
        v1_spec = {"title": "Оптика", "scenes": [{"id": "s1", "text": "Введение"}]}
        art = artifact_store.create_artifact(
            user_id="user_a",
            artifact_type="video",
            title="Законы оптики",
            root_prompt="Сделай обучающее видео по оптике",
            spec=v1_spec,
            assets_manifest={
                "s1": {"hash": artifact_store.compute_node_hash(v1_spec["scenes"][0])}
            },
            output_bytes=b"mp4-v1-bytes",
            output_filename="optics_v1.mp4",
            output_mime="video/mp4",
            metadata={"style": "educational"},
        )
        self.assertTrue(art.artifact_id.startswith("art_"))
        self.assertEqual(art.current_version, 1)
        self.assertIsNotNone(art.latest_version)
        self.assertTrue(Path(art.latest_version.output_file_path).is_file())

        # Ownership check on get & append
        self.assertIsNone(artifact_store.get_artifact(art.artifact_id, user_id="user_b"))
        with self.assertRaises(ValueError):
            artifact_store.append_version(
                art.artifact_id,
                "user_b",
                "Attempt hijack",
                {"title": "Hacked"},
            )

        # Append v2
        v2_spec = {"title": "Оптика", "scenes": [{"id": "s1", "text": "Обновлённое введение"}]}
        v2 = artifact_store.append_version(
            art.artifact_id,
            "user_a",
            "Пересними первую сцену",
            v2_spec,
            output_bytes=b"mp4-v2-bytes",
            output_filename="optics_v2.mp4",
            output_mime="video/mp4",
            metadata={"style": "educational", "edited": "s1"},
        )
        self.assertEqual(v2.version_num, 2)
        self.assertEqual(v2.parent_version_id, art.current_version_id)

        listed = artifact_store.list_user_artifacts("user_a", artifact_type="video")
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0].current_version, 2)

        versions = artifact_store.list_artifact_versions(art.artifact_id, user_id="user_a")
        self.assertEqual([v.version_num for v in versions], [1, 2])

        # Non-destructive rollback to v1 -> creates v3
        v3 = artifact_store.rollback_artifact(art.artifact_id, "user_a", 1)
        self.assertEqual(v3.version_num, 3)
        self.assertEqual(v3.spec, v1_spec)
        self.assertEqual(v3.metadata.get("rolled_back_from_version"), 1)
        versions_after = artifact_store.list_artifact_versions(art.artifact_id, user_id="user_a")
        self.assertEqual([v.version_num for v in versions_after], [1, 2, 3])

    def test_dirty_node_diff_and_missing_file_invalidation(self) -> None:
        cached_ok = Path(self._tmp.name) / "s1.mp4"
        cached_missing = Path(self._tmp.name) / "s2.mp4"
        cached_ok.write_bytes(b"ok")
        cached_missing.write_bytes(b"temp")
        cached_missing.unlink()

        prev_nodes = {
            "s0": {"text": "removed"},
            "s1": {"text": "unchanged"},
            "s2": {"text": "missing file"},
            "s3": {"text": "old text"},
        }
        next_nodes = {
            "s1": {"text": "unchanged"},
            "s2": {"text": "missing file"},
            "s3": {"text": "new text"},
            "s4": {"text": "brand new"},
        }
        prev_manifest = {
            "s1": {
                "hash": artifact_store.compute_node_hash(prev_nodes["s1"]),
                "path": str(cached_ok),
            },
            "s2": {
                "hash": artifact_store.compute_node_hash(prev_nodes["s2"]),
                "path": str(cached_missing),
            },
            "s3": {
                "hash": artifact_store.compute_node_hash(prev_nodes["s3"]),
                "path": str(cached_ok),
            },
        }

        diff = artifact_store.compute_dirty_nodes(prev_nodes, next_nodes, prev_manifest)
        self.assertEqual(diff.unchanged_nodes, ["s1"])
        self.assertEqual(diff.added_nodes, ["s4"])
        self.assertEqual(diff.removed_nodes, ["s0"])
        self.assertEqual(set(diff.dirty_nodes), {"s2", "s3", "s4"})
        self.assertEqual(diff.reusable_assets["s1"]["path"], str(cached_ok))

    def test_session_context_artifact_tracking_and_sql_recovery(self) -> None:
        pres = artifact_store.create_artifact(
            user_id="user_ctx",
            artifact_type="presentation",
            title="Клетка",
            root_prompt="Презентация про клетку",
            spec={"slides": [1, 2]},
        )
        vid = artifact_store.create_artifact(
            user_id="user_ctx",
            artifact_type="video",
            title="Клетка видео",
            root_prompt="Видео про клетку",
            spec={"scenes": [1]},
        )

        self.assertEqual(
            session_context.resolve_target_artifact_id("user_ctx", "presentation"),
            pres.artifact_id,
        )
        self.assertEqual(
            session_context.resolve_target_artifact_id("user_ctx", "video"),
            vid.artifact_id,
        )
        self.assertEqual(session_context.resolve_target_artifact_id("user_ctx"), vid.artifact_id)

        # Clear RAM cache and verify recovery from SQL
        session_context.clear_session_cache()
        self.assertEqual(
            session_context.resolve_target_artifact_id("user_ctx", "presentation"),
            pres.artifact_id,
        )
        self.assertEqual(
            session_context.resolve_target_artifact_id("user_ctx", "video"),
            vid.artifact_id,
        )


class TimedTTSSubtitleTests(unittest.IsolatedAsyncioTestCase):
    def test_resolve_voice_presets(self) -> None:
        self.assertEqual(voice_tts.resolve_voice("ru_female"), "ru-RU-SvetlanaNeural")
        self.assertEqual(
            voice_tts.resolve_voice("", language="kk", gender="female"), "kk-KZ-AigulNeural"
        )
        self.assertEqual(voice_tts.resolve_voice("en-US-JennyNeural"), "en-US-JennyNeural")

    async def test_word_boundary_100ns_conversion_and_cues(self) -> None:
        chunks = [
            {"type": "audio", "data": b"ID3fake"},
            {"type": "WordBoundary", "offset": 0, "duration": 4_000_000, "text": "Привет"},
            {"type": "WordBoundary", "offset": 4_500_000, "duration": 5_000_000, "text": "мир!"},
            {"type": "WordBoundary", "offset": 12_000_000, "duration": 6_000_000, "text": "Учим"},
            {
                "type": "WordBoundary",
                "offset": 18_500_000,
                "duration": 5_500_000,
                "text": "физику.",
            },
        ]

        class _FakeCommunicate:
            def __init__(self, text, voice, **kwargs):
                self.boundary = kwargs.get("boundary")

            async def stream(self):
                for ch in chunks:
                    yield ch

        with (
            patch.object(voice_tts.edge_tts, "Communicate", _FakeCommunicate),
            patch("app.ffmpeg_engine.probe_audio_duration_ms", return_value=2600),
        ):
            res = await voice_tts.synthesize_speech_with_timings("Привет мир! Учим физику.")

        self.assertEqual(res.boundary_type, "WordBoundary")
        self.assertEqual(res.duration_ms, 2600)
        self.assertEqual(len(res.word_timings), 4)
        self.assertEqual(res.word_timings[0].start_ms, 0)
        self.assertEqual(res.word_timings[0].end_ms, 400)
        self.assertEqual(res.word_timings[1].start_ms, 450)
        self.assertEqual(res.word_timings[1].end_ms, 950)
        self.assertEqual(len(res.cues), 2)
        self.assertEqual(res.cues[0].text, "Привет мир!")
        self.assertEqual(res.cues[1].text, "Учим физику.")

    async def test_fallback_to_sentence_and_estimated(self) -> None:
        class _FakeFallbackCommunicate:
            def __init__(self, text, voice, **kwargs):
                self.boundary = kwargs.get("boundary")

            async def stream(self):
                yield {"type": "audio", "data": b"mp3bytes"}
                if self.boundary == "SentenceBoundary":
                    yield {
                        "type": "SentenceBoundary",
                        "offset": 1_000_000,
                        "duration": 10_000_000,
                        "text": "Закон Ома прост.",
                    }

        with (
            patch.object(voice_tts.edge_tts, "Communicate", _FakeFallbackCommunicate),
            patch("app.ffmpeg_engine.probe_audio_duration_ms", return_value=1400),
        ):
            res = await voice_tts.synthesize_speech_with_timings("Закон Ома прост.")
        self.assertEqual(res.boundary_type, "SentenceBoundary")
        self.assertEqual(len(res.word_timings), 3)

        class _FakeEmptyBoundaryCommunicate:
            def __init__(self, text, voice, **kwargs):
                pass

            async def stream(self):
                yield {"type": "audio", "data": b"mp3bytes"}

        with (
            patch.object(voice_tts.edge_tts, "Communicate", _FakeEmptyBoundaryCommunicate),
            patch("app.ffmpeg_engine.probe_audio_duration_ms", return_value=1000),
        ):
            res2 = await voice_tts.synthesize_speech_with_timings("Два слова")
        self.assertEqual(res2.boundary_type, "estimated")
        self.assertEqual(len(res2.word_timings), 2)
        self.assertEqual(res2.word_timings[-1].end_ms, 1000)

    def test_timeline_srt_and_ass_formatting(self) -> None:
        r1 = voice_tts.TimedSpeechResult(
            audio_bytes=b"1",
            duration_ms=1000,
            voice=voice_tts.DEFAULT_VOICE,
            text="Первая сцена",
            cues=[
                voice_tts.SubtitleCue(
                    index=1,
                    start_ms=0,
                    end_ms=900,
                    text="Первая {сцена}",
                    words=[
                        voice_tts.WordTiming("Первая", 0, 400),
                        voice_tts.WordTiming("{сцена}", 400, 900),
                    ],
                )
            ],
        )
        r2 = voice_tts.TimedSpeechResult(
            audio_bytes=b"2",
            duration_ms=1200,
            voice=voice_tts.DEFAULT_VOICE,
            text="Вторая сцена",
            cues=[
                voice_tts.SubtitleCue(
                    index=1,
                    start_ms=100,
                    end_ms=1100,
                    text="Вторая сцена",
                    words=[
                        voice_tts.WordTiming("Вторая", 100, 600),
                        voice_tts.WordTiming("сцена", 600, 1100),
                    ],
                )
            ],
        )
        cues, markers = voice_tts.build_timeline_cues([(r1, 400), (r2, 200)])
        self.assertEqual(len(markers), 2)
        self.assertEqual(markers[0]["end_ms"], 1400)
        self.assertEqual(markers[1]["start_ms"], 1400)
        self.assertEqual(cues[1].start_ms, 1500)
        self.assertEqual(cues[1].end_ms, 2500)

        srt = voice_tts.format_srt(cues)
        self.assertIn("00:00:01,500 --> 00:00:02,500", srt)

        ass_16_9 = voice_tts.format_ass(cues, width=1920, height=1080)
        self.assertIn("PlayResX: 1920", ass_16_9)
        self.assertIn(",68,1", ass_16_9)
        self.assertIn(r"\kf40", ass_16_9)
        self.assertIn(r"\{сцена\}", ass_16_9)

        ass_9_16 = voice_tts.format_ass(cues, width=1080, height=1920, style_preset="bold_reels")
        self.assertIn("PlayResX: 1080", ass_9_16)
        self.assertIn(",340,1", ass_9_16)


class FFmpegEngineIntegrationTests(unittest.TestCase):
    def test_end_to_end_motion_audio_bgm_ducking_and_ass_mux(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            img1 = root / "scene1.png"
            img2 = root / "scene2.png"
            for idx, (path, bg) in enumerate([(img1, (22, 45, 92)), (img2, (16, 78, 66))], 1):
                im = Image.new("RGB", (1280, 720), bg)
                draw = ImageDraw.Draw(im)
                draw.rectangle([120, 120, 1160, 600], outline=(240, 240, 240), width=6)
                draw.text((160, 280), f"Knowly Scene {idx}", fill=(255, 255, 255))
                im.save(path, format="PNG")

            clip1 = root / "clip1.mp4"
            clip2 = root / "clip2.mp4"
            ffmpeg_engine.render_image_motion_clip(
                img1, clip1, duration_sec=1.0, width=1280, height=720, fps=24, motion="ken_burns_in"
            )
            ffmpeg_engine.render_image_motion_clip(
                img2, clip2, duration_sec=1.0, width=1280, height=720, fps=24, motion="static"
            )

            joined_video = root / "joined.mp4"
            ffmpeg_engine.concat_video_clips(
                [clip1, clip2],
                joined_video,
                crossfade_sec=0.25,
                width=1280,
                height=720,
                fps=24,
            )

            wav1 = root / "s1.wav"
            wav2 = root / "s2.wav"
            bgm = root / "bgm.wav"
            _write_sine_wav(wav1, duration_sec=0.7, freq_hz=440.0)
            _write_sine_wav(wav2, duration_sec=0.7, freq_hz=554.0)
            _write_sine_wav(bgm, duration_sec=2.0, freq_hz=220.0, amplitude=0.15)

            narr_wav = root / "narration.wav"
            ffmpeg_engine.concat_audio_with_pauses([(wav1, 300), (wav2, 200)], narr_wav)

            mixed_wav = root / "mixed.wav"
            ffmpeg_engine.mix_audio_with_bgm(
                narr_wav, mixed_wav, bgm_path=bgm, bgm_volume=0.18, ducking=True
            )

            ass_path = root / "subtitles.ass"
            cues = [
                voice_tts.SubtitleCue(
                    index=1,
                    start_ms=50,
                    end_ms=700,
                    text="Сцена один",
                    words=[
                        voice_tts.WordTiming("Сцена", 50, 350),
                        voice_tts.WordTiming("один", 350, 700),
                    ],
                ),
                voice_tts.SubtitleCue(
                    index=2,
                    start_ms=1000,
                    end_ms=1650,
                    text="Сцена два",
                    words=[
                        voice_tts.WordTiming("Сцена", 1000, 1300),
                        voice_tts.WordTiming("два", 1300, 1650),
                    ],
                ),
            ]
            ass_path.write_text(
                voice_tts.format_ass(cues, width=1280, height=720),
                encoding="utf-8",
            )

            final_mp4 = root / "final.mp4"
            ffmpeg_engine.mux_video_audio_subtitles(
                joined_video,
                mixed_wav,
                final_mp4,
                subtitles_ass_path=ass_path,
                preset="ultrafast",
            )

            qa = ffmpeg_engine.validate_video_qa(
                final_mp4,
                expected_min_duration_ms=1400,
                require_audio=True,
                expected_width=1280,
                expected_height=720,
            )
            self.assertTrue(qa["passed"], f"Video QA failed: {qa}")
            probe = qa["probe"]
            self.assertTrue(probe["has_video"])
            self.assertTrue(probe["has_audio"])
            self.assertEqual(probe["width"], 1280)
            self.assertEqual(probe["height"], 720)


if __name__ == "__main__":
    unittest.main()
