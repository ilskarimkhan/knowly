"""HTTP API routes for the Curated Educational News & Subject Feed Engine."""

from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.blocking import run
from app.db import db
from app.news import (
    CuratedNewsArticle,
    CuratedNewsStore,
    CuratedSource,
    NewsFeedResponse,
    NewsIngestRequest,
    RankedNewsArticle,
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
from app.security import owner

router = APIRouter(tags=["news"])


@router.get("/api/news/sources", response_model=list[CuratedSource])
async def list_sources(response: Response, user=Depends(owner)):
    """Returns the whitelist of permitted educational news sources with license attribution."""
    response.headers["Cache-Control"] = "private, no-store"
    return get_curated_sources()


@router.get("/api/news/feed", response_model=NewsFeedResponse)
async def get_feed(
    response: Response,
    subject_id: str | None = Query(default=None, description="Optional subject ID filter"),
    tag: str | None = Query(default=None, description="Optional tag filter"),
    limit: int = Query(default=10, ge=1, le=50, description="Items per page"),
    offset: int = Query(default=0, ge=0, description="Items offset"),
    user=Depends(owner),
):
    """Returns student-personalized educational news feed ranked by curriculum and weak topics."""
    response.headers["Cache-Control"] = "private, no-store"

    def work():
        store = CuratedNewsStore.get_instance()
        articles = store.list_articles()
        with db() as c:
            return rank_news_for_user(
                c=c,
                user=user,
                articles=articles,
                subject_id=subject_id,
                tag=tag,
                limit=limit,
                offset=offset,
            )

    return await run(work)


@router.get("/api/news/saved", response_model=list[RankedNewsArticle])
async def get_saved(response: Response, user=Depends(owner)):
    """Returns articles bookmarked by the student."""
    response.headers["Cache-Control"] = "private, no-store"

    def work():
        with db() as c:
            return get_user_saved_articles(c, user)

    return await run(work)


@router.get("/api/news/articles/{article_id}", response_model=RankedNewsArticle)
async def get_article(article_id: str, response: Response, user=Depends(owner)):
    """Returns details and 3-slide educational digest for a specific news article."""
    response.headers["Cache-Control"] = "private, no-store"

    def work():
        store = CuratedNewsStore.get_instance()
        article = store.get_article(article_id)
        if not article:
            raise HTTPException(404, "Educational news article not found")
        with db() as c:
            feed = rank_news_for_user(c, user, [article], limit=1, offset=0)
            if not feed.items:
                raise HTTPException(404, "Educational news article not found")
            return feed.items[0]

    return await run(work)


@router.post("/api/news/articles/{article_id}/save")
async def save_article(article_id: str, response: Response, user=Depends(owner)):
    """Bookmarks an educational article for the student."""
    response.headers["Cache-Control"] = "private, no-store"

    def work():
        with db(write=True) as c:
            return save_user_article(c, user, article_id)

    return await run(work)


@router.delete("/api/news/articles/{article_id}/save")
async def unsave_article(article_id: str, response: Response, user=Depends(owner)):
    """Removes an educational article bookmark."""
    response.headers["Cache-Control"] = "private, no-store"

    def work():
        with db(write=True) as c:
            return unsave_user_article(c, user, article_id)

    return await run(work)


@router.post("/api/news/articles/{article_id}/read")
async def mark_read(article_id: str, response: Response, user=Depends(owner)):
    """Marks an educational article as read."""
    response.headers["Cache-Control"] = "private, no-store"

    def work():
        with db(write=True) as c:
            return mark_user_article_read(c, user, article_id)

    return await run(work)


@router.post("/api/news/ingest")
async def ingest_news(body: NewsIngestRequest, user=Depends(owner)):
    """Ingests RSS/Atom feed content or structured article from an approved educational source."""
    source = get_source(body.source_id)
    store = CuratedNewsStore.get_instance()
    added_count = 0

    if body.xml_content:
        articles = parse_rss_or_atom(body.xml_content, source)
        for art in articles:
            if store.add_article(art):
                added_count += 1
        return {"status": "ingested", "source_id": source.source_id, "added_count": added_count}

    # Direct single-article ingestion
    if not body.title or not body.canonical_url:
        raise HTTPException(422, "Ingesting a single article requires title and canonical_url")

    canonical_url = validate_article_url(body.canonical_url, source)
    now = time.time()
    pub_ts = body.published_at or now

    import hashlib

    article_id = hashlib.sha256(f"{source.source_id}:{canonical_url}".encode()).hexdigest()[:16]
    subj_tags = body.subject_tags or source.default_subject_tags
    exam_tags = body.exam_tags or ["ЕНТ", "ЕГЭ", "Олимпиады"]
    slides = generate_digest_slides(body.title, body.snippet or body.title, subj_tags, exam_tags)

    article = CuratedNewsArticle(
        id=article_id,
        source_id=source.source_id,
        source_name=source.name,
        canonical_url=canonical_url,
        title=body.title.strip(),
        published_at=pub_ts,
        published_iso=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(pub_ts)),
        snippet=body.snippet or body.title,
        license_type=source.license_type,
        license_notice=source.license_notice,
        subject_tags=subj_tags,
        exam_tags=exam_tags,
        slides=slides,
    )

    is_new = store.add_article(article)
    return {
        "status": "ingested" if is_new else "duplicate_skipped",
        "article_id": article_id,
        "is_new": is_new,
    }
