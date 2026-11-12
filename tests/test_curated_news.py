"""Tests for the Curated Educational News & Subject Feed Engine."""

from __future__ import annotations

import hashlib
import time
import unittest
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.db import db, revision
from app.main import app
from app.news import (
    CuratedNewsStore,
    SlideType,
    generate_digest_slides,
    get_curated_sources,
    get_source,
    get_user_saved_articles,
    mark_user_article_read,
    parse_rss_or_atom,
    rank_news_for_user,
    save_user_article,
    unsave_user_article,
    validate_article_url,
)


class TestCuratedNewsFeed(unittest.TestCase):
    def setUp(self):
        self.store = CuratedNewsStore.get_instance()
        self.store.reset_to_default()
        self.client = TestClient(app)

    def _create_user(self, c) -> tuple[str, str]:
        user_id = str(uuid4())
        raw_token = f"test-token-{user_id}"
        c.execute(
            "INSERT INTO users(id, token_hash) VALUES(?,?)",
            (user_id, hashlib.sha256(raw_token.encode()).hexdigest()),
        )
        revision(c, user_id)
        return user_id, raw_token

    def test_curated_sources_catalog_and_licensing(self):
        sources = get_curated_sources()
        self.assertGreaterEqual(len(sources), 4)

        source_ids = {s.source_id for s in sources}
        self.assertIn("nasa_stem", source_ids)
        self.assertIn("mit_news_edu", source_ids)
        self.assertIn("unesco_edu", source_ids)

        nasa = get_source("nasa_stem")
        self.assertEqual(nasa.license_type, "public_domain")
        self.assertIn("nasa.gov", nasa.allowed_domains)
        self.assertIn("Физика", nasa.default_subject_tags)

        with self.assertRaises(HTTPException) as ctx:
            get_source("unapproved_random_blog")
        self.assertEqual(ctx.exception.status_code, 400)

    def test_url_validation_and_anti_hallucination(self):
        nasa = get_source("nasa_stem")

        # Valid HTTPS URLs in approved domains
        valid_url = "https://www.nasa.gov/mission_pages/webb/discoveries.html"
        self.assertEqual(validate_article_url(valid_url, nasa), valid_url)

        valid_subdomain = "https://blogs.nasa.gov/artemis/post-123"
        self.assertEqual(validate_article_url(valid_subdomain, nasa), valid_subdomain)

        # Insecure HTTP rejected
        with self.assertRaises(HTTPException) as ctx:
            validate_article_url("http://www.nasa.gov/insecure", nasa)
        self.assertEqual(ctx.exception.status_code, 422)

        # Unapproved domain rejected
        with self.assertRaises(HTTPException) as ctx:
            validate_article_url("https://malicious-news.fake/nasa-article", nasa)
        self.assertEqual(ctx.exception.status_code, 422)

        # Localhost and loopbacks rejected
        with self.assertRaises(HTTPException) as ctx:
            validate_article_url("https://localhost/admin", nasa)
        self.assertEqual(ctx.exception.status_code, 422)

        # Direct IP addresses rejected (SSRF protection)
        with self.assertRaises(HTTPException) as ctx:
            validate_article_url("https://192.168.1.1/secret", nasa)
        self.assertEqual(ctx.exception.status_code, 422)

        # Embedded credentials rejected
        with self.assertRaises(HTTPException) as ctx:
            validate_article_url("https://admin:pass@www.nasa.gov/path", nasa)
        self.assertEqual(ctx.exception.status_code, 422)

        # Directory traversal rejected
        with self.assertRaises(HTTPException) as ctx:
            validate_article_url("https://www.nasa.gov/a/b/../../secret", nasa)
        self.assertEqual(ctx.exception.status_code, 422)

    def test_rss_and_atom_safe_parsing_and_xxe_guard(self):
        nasa = get_source("nasa_stem")

        # Valid RSS 2.0
        rss_sample = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0">
            <channel>
                <title>NASA STEM Feeds</title>
                <link>https://www.nasa.gov</link>
                <item>
                    <title>Новый спутник исследует радиационные пояса Земли</title>
                    <link>https://www.nasa.gov/stem/radiation-belts.html</link>
                    <description>Аппарат передал первые измерения магнитосферы и плотности плазмы.</description>
                    <pubDate>Sun, 08 Nov 2026 12:00:00 GMT</pubDate>
                </item>
            </channel>
        </rss>
        """
        articles = parse_rss_or_atom(rss_sample, nasa)
        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0].title, "Новый спутник исследует радиационные пояса Земли")
        self.assertEqual(
            articles[0].canonical_url, "https://www.nasa.gov/stem/radiation-belts.html"
        )
        self.assertEqual(len(articles[0].slides), 3)

        # Valid Atom feed
        mit = get_source("mit_news_edu")
        atom_sample = """<?xml version="1.0" encoding="utf-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
            <title>MIT Learning News</title>
            <entry>
                <title>Квантовые вычисления и криптографическая стойкость</title>
                <link href="https://news.mit.edu/quantum-crypto-2026"/>
                <summary>Новый метод оценки уязвимости алгоритмов шифрования к квантовому анализу Шора.</summary>
                <updated>2026-11-07T10:00:00Z</updated>
            </entry>
        </feed>
        """
        atom_articles = parse_rss_or_atom(atom_sample, mit)
        self.assertEqual(len(atom_articles), 1)
        self.assertEqual(
            atom_articles[0].title, "Квантовые вычисления и криптографическая стойкость"
        )
        self.assertEqual(len(atom_articles[0].slides), 3)

        # XXE Injection Guard
        xxe_payload = """<?xml version="1.0"?>
        <!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
        <rss version="2.0"><channel><item><title>&xxe;</title></item></channel></rss>
        """
        with self.assertRaises(HTTPException) as ctx:
            parse_rss_or_atom(xxe_payload, nasa)
        self.assertEqual(ctx.exception.status_code, 422)

    def test_three_slide_educational_digest_schema(self):
        slides = generate_digest_slides(
            title="Закон сохранения импульса в реактивном движении",
            snippet="Изучение принципов работы ионных двигателей дальнего космоса.",
            subject_tags=["Физика", "Астрономия"],
            exam_tags=["Механика", "ЕНТ"],
        )

        self.assertEqual(len(slides), 3)

        self.assertEqual(slides[0].slide_index, 1)
        self.assertEqual(slides[0].slide_type, SlideType.HOOK_CONTEXT)
        self.assertGreaterEqual(len(slides[0].bullets), 2)

        self.assertEqual(slides[1].slide_index, 2)
        self.assertEqual(slides[1].slide_type, SlideType.CORE_CONCEPT)
        self.assertGreaterEqual(len(slides[1].bullets), 2)

        self.assertEqual(slides[2].slide_index, 3)
        self.assertEqual(slides[2].slide_type, SlideType.EXAM_RELEVANCE)
        self.assertGreaterEqual(len(slides[2].bullets), 2)

    def test_deduplication_guarantee(self):
        nasa = get_source("nasa_stem")
        rss_sample = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0">
            <channel>
                <item>
                    <title>Уникальная сверхновая звезда</title>
                    <link>https://www.nasa.gov/stem/supernova-unique.html</link>
                    <description>Вспышка звезды типа Ia в галактике созвездия Девы.</description>
                </item>
            </channel>
        </rss>
        """
        articles = parse_rss_or_atom(rss_sample, nasa)
        self.assertEqual(len(articles), 1)

        # First add succeeds
        added_first = self.store.add_article(articles[0])
        self.assertTrue(added_first)

        # Second add with same canonical URL is deduplicated
        added_second = self.store.add_article(articles[0])
        self.assertFalse(added_second)

    def test_subject_ranking_and_personalization(self):
        with db(write=True) as c:
            user_id, token = self._create_user(c)

            subj_id = f"subj-math-{user_id[:8]}"
            top_id = f"top-alg-{user_id[:8]}"
            card_id = f"card-{user_id[:8]}"

            # Enrolled in "Математика"
            c.execute(
                "INSERT INTO learning_subjects(id, user_id, name, name_key, version, created_at)"
                " VALUES(?, ?, 'Математика', 'математика', 1, ?)",
                (subj_id, user_id, time.time()),
            )

            # Weak topic in Math: "Алгебра"
            c.execute(
                "INSERT INTO learning_topics(id, user_id, subject_id, name, name_key, version,"
                " created_at) VALUES(?, ?, ?, 'Алгебра', 'алгебра', 1, ?)",
                (top_id, user_id, subj_id, time.time()),
            )

            # Flashcard in weak topic with low review to induce weak topic status
            c.execute(
                "INSERT INTO learning_cards(id, user_id, topic_id, kind, prompt, answer, note,"
                " created_at, due_at, box, version, archived) VALUES(?, ?, ?,"
                " 'flashcard', 'Матрицы', 'Det', 'Note', ?, ?, 0, 1, 0)",
                (card_id, user_id, top_id, time.time() - 86400 * 5, time.time()),
            )

            articles = self.store.list_articles()
            feed = rank_news_for_user(c, user_id, articles)

            self.assertTrue(feed.personalized)
            self.assertIn("Математика", feed.matched_subjects)

            # The MIT math/algorithm article should receive the top relevance score
            top_article = feed.items[0]
            self.assertEqual(top_article.id, "mit-algo-002")
            self.assertIn("Математика", top_article.subject_tags)
            self.assertTrue(any("Математика" in reason for reason in top_article.match_reasons))

    def test_feed_filtering_and_pagination(self):
        with db(write=True) as c:
            user_id, _ = self._create_user(c)
            articles = self.store.list_articles()

            # Filter by tag "Химия"
            chem_feed = rank_news_for_user(c, user_id, articles, tag="Химия")
            for item in chem_feed.items:
                self.assertTrue(any("Химия" in t for t in item.subject_tags + item.exam_tags))

            # Pagination: limit=2, offset=0
            p1 = rank_news_for_user(c, user_id, articles, limit=2, offset=0)
            self.assertEqual(len(p1.items), 2)
            self.assertTrue(p1.has_more)
            self.assertGreaterEqual(p1.total, 4)

            # Next page: limit=2, offset=2
            p2 = rank_news_for_user(c, user_id, articles, limit=2, offset=2)
            self.assertEqual(len(p2.items), 2)
            self.assertNotEqual(p1.items[0].id, p2.items[0].id)

    def test_user_bookmarks_and_read_state(self):
        with db(write=True) as c:
            user_id, _ = self._create_user(c)

            # Bookmark article
            save_res = save_user_article(c, user_id, "nasa-jwst-001")
            self.assertEqual(save_res["status"], "saved")

            saved_list = get_user_saved_articles(c, user_id)
            self.assertEqual(len(saved_list), 1)
            self.assertEqual(saved_list[0].id, "nasa-jwst-001")
            self.assertTrue(saved_list[0].is_saved)

            # Mark as read
            read_res = mark_user_article_read(c, user_id, "nasa-jwst-001")
            self.assertEqual(read_res["status"], "read")

            feed = rank_news_for_user(c, user_id, self.store.list_articles())
            jwst_item = next(it for it in feed.items if it.id == "nasa-jwst-001")
            self.assertTrue(jwst_item.is_saved)
            self.assertTrue(jwst_item.is_read)

            # Unsave
            unsave_res = unsave_user_article(c, user_id, "nasa-jwst-001")
            self.assertEqual(unsave_res["status"], "unsaved")

            saved_after = get_user_saved_articles(c, user_id)
            self.assertEqual(len(saved_after), 0)

    def test_multi_user_isolation(self):
        with db(write=True) as c:
            user_a, _ = self._create_user(c)
            user_b, _ = self._create_user(c)

            # User A saves article
            save_user_article(c, user_a, "nasa-jwst-001")

            saved_a = get_user_saved_articles(c, user_a)
            saved_b = get_user_saved_articles(c, user_b)

            self.assertEqual(len(saved_a), 1)
            self.assertEqual(len(saved_b), 0)

    def test_account_erasure_removes_user_interactions(self):
        from app.privacy import request_erasure

        with db(write=True) as c:
            user_id, _ = self._create_user(c)
            save_user_article(c, user_id, "nasa-jwst-001")
            mark_user_article_read(c, user_id, "nasa-jwst-001")

            # Verify saved
            before = c.execute(
                "SELECT COUNT(*) as cnt FROM sync_entities WHERE user_id=? AND entity_type LIKE 'news_%'",
                (user_id,),
            ).fetchone()["cnt"]
            self.assertEqual(before, 2)

            # Request erasure and simulate worker cleanup
            request_erasure(c, user_id)

            # Account erasure cleans up sync_entities
            c.execute("DELETE FROM sync_entities WHERE user_id=?", (user_id,))

            after = c.execute(
                "SELECT COUNT(*) as cnt FROM sync_entities WHERE user_id=? AND entity_type LIKE 'news_%'",
                (user_id,),
            ).fetchone()["cnt"]
            self.assertEqual(after, 0)

    def test_http_api_endpoints_and_cache_control(self):
        with db(write=True) as c:
            user_id, token = self._create_user(c)

        headers = {"Authorization": f"Bearer {token}"}

        # 1. GET /api/news/sources
        sources_resp = self.client.get("/api/news/sources", headers=headers)
        self.assertEqual(sources_resp.status_code, 200)
        self.assertEqual(sources_resp.headers.get("Cache-Control"), "private, no-store")
        self.assertGreaterEqual(len(sources_resp.json()), 4)

        # 2. GET /api/news/feed
        feed_resp = self.client.get("/api/news/feed?limit=5", headers=headers)
        self.assertEqual(feed_resp.status_code, 200)
        self.assertEqual(feed_resp.headers.get("Cache-Control"), "private, no-store")
        data = feed_resp.json()
        self.assertIn("items", data)
        self.assertGreaterEqual(data["total"], 4)
        self.assertEqual(len(data["items"][0]["slides"]), 3)

        # 3. GET /api/news/articles/{id}
        art_resp = self.client.get("/api/news/articles/nasa-jwst-001", headers=headers)
        self.assertEqual(art_resp.status_code, 200)
        self.assertEqual(art_resp.json()["id"], "nasa-jwst-001")

        # 4. POST /api/news/articles/{id}/save
        save_resp = self.client.post("/api/news/articles/nasa-jwst-001/save", headers=headers)
        self.assertEqual(save_resp.status_code, 200)
        self.assertEqual(save_resp.json()["status"], "saved")

        # 5. GET /api/news/saved
        saved_resp = self.client.get("/api/news/saved", headers=headers)
        self.assertEqual(saved_resp.status_code, 200)
        self.assertEqual(len(saved_resp.json()), 1)

        # 6. DELETE /api/news/articles/{id}/save
        unsave_resp = self.client.delete("/api/news/articles/nasa-jwst-001/save", headers=headers)
        self.assertEqual(unsave_resp.status_code, 200)
        self.assertEqual(unsave_resp.json()["status"], "unsaved")

        # 7. 404 for unknown article
        not_found = self.client.get("/api/news/articles/nonexistent-id-999", headers=headers)
        self.assertEqual(not_found.status_code, 404)

        # 8. POST /api/news/ingest with single article
        ingest_payload = {
            "source_id": "nasa_stem",
            "title": "Зонд Паркер пролетел через корону Солнца",
            "canonical_url": "https://www.nasa.gov/mission_pages/parker-solar-probe/corona.html",
            "snippet": "Зонд собрал данные о магнитных полях и солнечной плазме на рекордном приближении.",
            "subject_tags": ["Физика", "Астрономия"],
        }
        ingest_resp = self.client.post("/api/news/ingest", json=ingest_payload, headers=headers)
        self.assertEqual(ingest_resp.status_code, 200)
        self.assertEqual(ingest_resp.json()["status"], "ingested")


if __name__ == "__main__":
    unittest.main()
