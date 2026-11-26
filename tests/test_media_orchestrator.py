"""Tests for Unified Media & Asset Orchestrator (Stage 2): images, videos, web grounding, cache, and routing."""

from __future__ import annotations

import io
import json
import os
import tempfile
from unittest.mock import AsyncMock, patch

from PIL import Image

from app.ai_router import FreeAIRouter
from app.brain_orchestrator import orchestrate_telegram_turn, process_user_request
from app.media_orchestrator import (
    MediaImageAsset,
    _build_scholarly_query,
    _cache_get,
    _cache_put,
    _fetch_openalex_web_sources,
    _reconstruct_openalex_abstract,
    clear_media_cache,
    expand_bilingual_image_queries,
    fetch_youtube_transcript_or_summary,
    normalize_wikimedia_thumb_url,
    parse_youtube_initial_data_videos,
    passes_media_stage12_filter,
    score_image_candidate,
    search_educational_web,
    search_verified_images,
)
from app.reflex_gate import IntentType, extract_deterministic_intent
from tests.test_calendar import CalendarFixture


def _make_png_bytes(
    width: int = 800, height: int = 500, bg: tuple[int, int, int] = (255, 255, 255)
) -> bytes:
    img = Image.new("RGB", (width, height), bg)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestMediaOrchestrator(CalendarFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.media_tmp = tempfile.TemporaryDirectory()
        self.env_extra = patch.dict(
            os.environ,
            {"KNOWLY_OFFLINE": "1", "KNOWLY_MEDIA_CACHE_DIR": self.media_tmp.name},
        )
        self.env_extra.start()
        clear_media_cache()

    async def asyncTearDown(self):
        clear_media_cache()
        self.env_extra.stop()
        self.media_tmp.cleanup()
        await super().asyncTearDown()

    def test_wikimedia_thumb_url_normalization_avoids_400_bucket(self):
        bad = "https://upload.wikimedia.org/wikipedia/commons/thumb/0/07/CoulombsLaw.svg/1200px-CoulombsLaw.svg.png"
        fixed = normalize_wikimedia_thumb_url(bad, width=1280)
        self.assertIn("/1280px-", fixed)
        self.assertNotIn("/1200px-", fixed)

        small = (
            "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Test.svg/320px-Test.svg.png"
        )
        self.assertIn("/1280px-", normalize_wikimedia_thumb_url(small, width=1280))
        self.assertIn("/960px-", normalize_wikimedia_thumb_url(bad, width=960))

    def test_stage12_filter_and_bilingual_expansion(self):
        self.assertFalse(
            passes_media_stage12_filter(
                "https://commons.wikimedia.org/wiki/File:World_map-ar.svg",
                "Arabic map",
                "ru",
                "map",
            )
        )
        self.assertFalse(
            passes_media_stage12_filter(
                "https://example.com/lightning_sunset_night.jpg",
                "Thunderstorm at night",
                "ru",
                "map",
            )
        )
        self.assertFalse(
            passes_media_stage12_filter(
                "https://example.com/shutterstock_cell_diagram.png",
                "Watermarked diagram",
                "ru",
                "diagram",
            )
        )
        self.assertFalse(
            passes_media_stage12_filter(
                "https://upload.wikimedia.org/wikipedia/commons/0/00/Chloroplast_structure_et.svg",
                "Estonian chloroplast diagram",
                "ru",
                "diagram",
            )
        )
        self.assertTrue(
            passes_media_stage12_filter(
                "https://upload.wikimedia.org/wikipedia/commons/e/ea/Chloroplast_diagram.svg",
                "Chloroplast structure in photosynthesis",
                "ru",
                "diagram",
            )
        )

        queries = expand_bilingual_image_queries(["Найди схему фотосинтеза"], language="ru")
        self.assertTrue(any("Photosynthesis" in q for q in queries))

    def test_persistent_disk_and_sql_media_cache_roundtrip(self):
        png_bytes = _make_png_bytes()
        asset = MediaImageAsset(
            url="https://upload.wikimedia.org/wikipedia/commons/demo.png",
            source_url="https://commons.wikimedia.org/wiki/File:demo.png",
            title="Chloroplast Diagram",
            description="Plant organelle diagram",
            source_name="Wikimedia Commons (CC BY-SA)",
            attribution="Источник: Wikimedia Commons (CC BY-SA)",
            png_bytes=png_bytes,
            width=800,
            height=500,
            md5="deadbeef1234",
            vision_verified=True,
        )
        _cache_put("test_cache_key_1", "image", "Фотосинтез", [asset])
        # Immediate RAM cache hit must also set cached=True without mutating cached=False
        ram_hit = _cache_get("test_cache_key_1", ttl_sec=3600.0)
        self.assertIsNotNone(ram_hit)
        self.assertTrue(ram_hit[0].cached)
        self.assertFalse(asset.cached)

        clear_media_cache()

        hit = _cache_get("test_cache_key_1", ttl_sec=3600.0)
        self.assertIsNotNone(hit)
        self.assertEqual(len(hit), 1)
        self.assertEqual(hit[0].png_bytes, png_bytes)
        self.assertTrue(hit[0].cached)

    def test_diagram_relevance_scoring_beats_space_photo(self):
        space_photo = {
            "url": "https://upload.wikimedia.org/wikipedia/commons/thumb/1/12/Top_of_Atmosphere.jpg/1280px-Top_of_Atmosphere.jpg",
            "title": "File:Top of Atmosphere.jpg",
            "description": "View from space shuttle expedition horizon above Earth atmosphere",
            "source": "Wikimedia Commons",
        }
        layers_svg = {
            "url": "https://upload.wikimedia.org/wikipedia/commons/thumb/a/a2/Earth_atmosphere_layers-ru.svg/1280px-Earth_atmosphere_layers-ru.svg.png",
            "title": "File:Earth atmosphere layers-ru.svg",
            "description": "Схема слои атмосферы Земли: тропосфера, стратосфера",
            "source": "Wikimedia Commons",
        }
        s_photo = score_image_candidate(
            space_photo,
            queries=["Атмосфера Земли слои", "Earth atmosphere layers diagram"],
            topic="Атмосфера Земли слои",
            visual_kind="diagram",
            doc_lang="ru",
        )
        s_diag = score_image_candidate(
            layers_svg,
            queries=["Атмосфера Земли слои", "Earth atmosphere layers diagram"],
            topic="Атмосфера Земли слои",
            visual_kind="diagram",
            doc_lang="ru",
        )
        titan_svg = {
            "url": "https://upload.wikimedia.org/wikipedia/commons/thumb/d/d3/Formation_of_tholins_in_Titan%27s_upper_atmosphere-ru.svg/1280px-test.png",
            "title": "File:Formation of tholins in Titan's upper atmosphere-ru.svg",
            "description": "Titan upper atmosphere chemistry",
            "source": "Wikimedia Commons",
        }
        s_titan = score_image_candidate(
            titan_svg,
            queries=["Атмосфера Земли слои", "Earth atmosphere layers diagram"],
            topic="Атмосфера Земли слои",
            visual_kind="diagram",
            doc_lang="ru",
        )
        self.assertGreater(s_diag, s_photo)
        self.assertGreater(s_diag, s_titan)

    async def test_scholarly_query_and_openalex_offtopic_filter(self):
        oa_q, stems = _build_scholarly_query("Закон Ома электродинамика")
        self.assertIn("Ohm", oa_q)
        self.assertIn("ohm", stems)

        class _FakeOaResp:
            def __init__(self):
                self.status_code = 200

            def json(self):
                return {
                    "results": [
                        {
                            "title": "Solar Water Splitting Cells",
                            "doi": "https://doi.org/10.1000/solar",
                            "abstract_inverted_index": {
                                "Solar": [0],
                                "hydrogen": [1],
                                "catalysis": [2],
                            },
                        },
                        {
                            "title": "Experimental verification of Ohm's law in conductive circuits",
                            "doi": "https://doi.org/10.1000/ohm",
                            "abstract_inverted_index": {
                                "Electrical": [0],
                                "resistance": [1],
                                "and": [2],
                                "Ohm's": [3],
                                "law": [4],
                            },
                            "publication_year": 2024,
                        },
                    ]
                }

        class _FakeOaClient:
            async def get(self, url, **kwargs):
                return _FakeOaResp()

        oa_hits = await _fetch_openalex_web_sources(_FakeOaClient(), oa_q, stems)
        self.assertEqual(len(oa_hits), 1)
        self.assertIn("Ohm's law", oa_hits[0].title)

    async def test_pubchem_fast_path_skips_slow_wiki_when_chemical(self):
        pubchem_png = _make_png_bytes(width=300, height=300)
        called_urls: list[str] = []

        class _FastResp:
            def __init__(self, status_code: int, content: bytes = b""):
                self.status_code = status_code
                self.content = content

        class _FastClient:
            def __init__(self, *a, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def get(self, url, **kwargs):
                called_urls.append(str(url))
                if "pubchem.ncbi" in str(url):
                    return _FastResp(200, pubchem_png * 4)
                return _FastResp(404)

        with (
            patch.dict(os.environ, {"KNOWLY_OFFLINE": "0"}),
            patch("app.media_orchestrator.httpx.AsyncClient", new=_FastClient),
        ):
            imgs = await search_verified_images(
                ["Глюкоза формула строение"],
                visual_kind="diagram",
                language="ru",
                topic="Глюкоза",
                count=1,
                enable_vision=False,
                use_cache=False,
            )
            self.assertEqual(len(imgs), 1)
            self.assertIn("PubChem", imgs[0].source_name)
            self.assertTrue(all("pubchem.ncbi" in u for u in called_urls))

    def test_youtube_initial_data_filtering_and_ranking(self):
        fake_payload = {
            "contents": {
                "items": [
                    {
                        "videoRenderer": {
                            "videoId": "short123456",
                            "title": {"runs": [{"text": "Фотосинтез за 30 секунд #shorts"}]},
                            "lengthText": {"simpleText": "0:35"},
                            "ownerText": {"runs": [{"text": "ShortsCh"}]},
                        }
                    },
                    {
                        "videoRenderer": {
                            "videoId": "music123456",
                            "title": {"runs": [{"text": "Фотосинтез Official Music Video Remix"}]},
                            "lengthText": {"simpleText": "3:40"},
                            "ownerText": {"runs": [{"text": "Vevo"}]},
                        }
                    },
                    {
                        "videoRenderer": {
                            "videoId": "eduVideo123",
                            "title": {
                                "runs": [{"text": "Фотосинтез: урок биологии 10 класс объяснение"}]
                            },
                            "lengthText": {"simpleText": "11:25"},
                            "ownerText": {"runs": [{"text": "GetAClass Физика и Биология"}]},
                            "shortViewCountText": {"simpleText": "120 тыс. просмотров"},
                        }
                    },
                ]
            }
        }
        fake_html = f"<html><script>var ytInitialData = {json.dumps(fake_payload)};</script></html>"
        vids = parse_youtube_initial_data_videos(
            fake_html, "фотосинтез", language="ru", max_results=3
        )
        self.assertEqual(len(vids), 1)
        self.assertEqual(vids[0].video_id, "eduVideo123")
        self.assertEqual(vids[0].duration_sec, 11 * 60 + 25)
        self.assertIn("watch?v=eduVideo123", vids[0].url)

    def test_openalex_abstract_reconstruction(self):
        inv = {
            "Photosynthesis": [0],
            "converts": [1],
            "light": [2],
            "energy": [3],
            "into": [4],
            "ATP.": [5],
        }
        self.assertEqual(
            _reconstruct_openalex_abstract(inv), "Photosynthesis converts light energy into ATP."
        )

    def test_vision_fallback_provider_configured(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}, clear=False):
            providers = FreeAIRouter().get_providers("vision")
            models = [p["model"] for p in providers]
            self.assertGreaterEqual(len(models), 2)
            self.assertIn("gemini-2.5-flash-lite", models)

    async def test_video_and_image_routing_and_web_consent_preserved(self):
        # Video routing in Reflex Gate & Orchestrator
        det_vid = extract_deterministic_intent("Найди видеоурок про фотосинтез")
        self.assertEqual(det_vid.intent, IntentType.MEDIA_VIDEO)

        # Visual image search routing in Reflex Gate
        det_img = extract_deterministic_intent("Покажи схему хлоропласта")
        self.assertEqual(det_img.intent, IntentType.GENERATE_VISUAL)

        # Worker passthrough for consent-guarded web_search MUST remain intact
        with patch.dict(os.environ, {"KNOWLY_OFFLINE": "1"}):
            res_pass = await orchestrate_telegram_turn("u1", "Найди в интернете закон Кулона")
            self.assertIsNone(res_pass)

        with patch(
            "app.media_orchestrator.search_educational_videos", new=AsyncMock(return_value=[])
        ):
            res_vid = await process_user_request("Видеоурок по тригонометрии", user_id=self.user)
            self.assertEqual(res_vid.action_type, "media_video")

    async def test_youtube_transcript_and_web_grounding_chat(self):
        # Test transcript parser with mocked HTTP responses (with online flag patched locally)
        class _Resp:
            def __init__(self, status_code: int, text: str = "", json_data: dict | None = None):
                self.status_code = status_code
                self.text = text
                self._json = json_data or {}

            def json(self):
                return self._json

        async def _fake_get(url, **kwargs):
            if "oembed" in url:
                return _Resp(
                    200,
                    json_data={"title": "Закон Ома простыми словами", "author_name": "PhysicsPro"},
                )
            if "watch?v=" in url:
                tracks = [
                    {"languageCode": "ru", "baseUrl": "https://www.youtube.com/api/timedtext?v=abc"}
                ]
                return _Resp(200, text=f'<html>"captionTracks":{json.dumps(tracks)}</html>')
            if "timedtext" in url:
                return _Resp(
                    200,
                    text="<transcript><text>Сила тока прямо пропорциональна напряжению.</text></transcript>",
                )
            return _Resp(404)

        class _FakeClient:
            def __init__(self, *a, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def get(self, url, **kwargs):
                return await _fake_get(url, **kwargs)

        with (
            patch.dict(os.environ, {"KNOWLY_OFFLINE": "0"}),
            patch("app.media_orchestrator.httpx.AsyncClient", new=_FakeClient),
        ):
            yt = await fetch_youtube_transcript_or_summary("https://youtu.be/dQw4w9WgXcQ")
            self.assertIsNotNone(yt)
            self.assertEqual(yt["title"], "Закон Ома простыми словами")
            self.assertIn("Сила тока", yt["transcript"])

        # Test web grounding wired into _fast_chat_reply with citations
        from app.media_orchestrator import MediaWebSource

        fake_sources = [
            MediaWebSource(
                title="Фотосинтез — Википедия (RU)",
                url="https://ru.wikipedia.org/wiki/%D0%A4%D0%BE%D1%82%D0%BE%D1%81%D0%B8%D0%BD%D1%82%D0%B5%D0%B7",
                domain="ru.wikipedia.org",
                snippet="Фотосинтез — процесс синтеза органических веществ за счёт энергии света.",
            )
        ]
        with (
            patch.dict(os.environ, {"KNOWLY_OFFLINE": "0"}),
            patch(
                "app.media_orchestrator.search_educational_web",
                new=AsyncMock(return_value=fake_sources),
            ),
            patch(
                "app.ai_router.FreeAIRouter.chat_or_code",
                new=AsyncMock(return_value="Фотосинтез идёт в хлоропластах [1]."),
            ),
        ):
            res_chat = await process_user_request("Объясни что такое фотосинтез", user_id=self.user)
            self.assertEqual(res_chat.action_type, "chat")
            self.assertIn("Источники:", res_chat.text)
            self.assertIn("ru.wikipedia.org", res_chat.text)

        # Keep mypy/lint clean on imported helper
        _ = search_educational_web
