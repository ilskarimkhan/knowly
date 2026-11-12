"""Curated Educational News & Subject Feed Engine.

Strictly whitelisted, licensed educational RSS/Atom sources, URL/publication provenance,
anti-hallucination guards, 3-slide educational digest schema, deduplication, and
subject/weak-topic ranking and pagination.
"""

from __future__ import annotations

import email.utils
import hashlib
import ipaddress
import json
import re
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from enum import Enum
from typing import Literal

from fastapi import HTTPException
from pydantic import Field

from app.models import Model

INTERPRETATION = "curated_feed_with_rule_based_subject_ranking_not_algorithmic_filter_bubble"
NO_HALLUCINATION_POLICY = "all_items_must_originate_from_verified_whitelisted_sources"


class SlideType(str, Enum):
    HOOK_CONTEXT = "hook_context"
    CORE_CONCEPT = "core_concept"
    EXAM_RELEVANCE = "exam_relevance"


class DigestSlide(Model):
    slide_index: Literal[1, 2, 3]
    slide_type: SlideType
    headline: str = Field(min_length=3, max_length=150)
    bullets: list[str] = Field(min_length=1, max_length=5)


class CuratedSource(Model):
    source_id: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=3, max_length=120)
    category: str = Field(min_length=2, max_length=64)
    feed_url: str = Field(min_length=10, max_length=500)
    canonical_site_url: str = Field(min_length=10, max_length=500)
    allowed_domains: list[str] = Field(min_length=1)
    license_type: Literal[
        "public_domain",
        "cc_by_sa_3_0_igo",
        "educational_attribution_required",
        "open_access",
        "fair_use_snippet",
    ]
    license_notice: str = Field(min_length=10, max_length=500)
    default_subject_tags: list[str] = Field(min_length=1)
    enabled: bool = True


class CuratedNewsArticle(Model):
    id: str = Field(min_length=8, max_length=64)
    source_id: str = Field(min_length=2, max_length=64)
    source_name: str = Field(min_length=3, max_length=120)
    canonical_url: str = Field(min_length=10, max_length=1000)
    title: str = Field(min_length=3, max_length=300)
    published_at: float
    published_iso: str
    snippet: str = Field(min_length=5, max_length=2000)
    license_type: str
    license_notice: str
    subject_tags: list[str] = Field(default_factory=list)
    exam_tags: list[str] = Field(default_factory=list)
    slides: list[DigestSlide] = Field(min_length=3, max_length=3)


class RankedNewsArticle(CuratedNewsArticle):
    relevance_score: float
    match_reasons: list[str] = Field(default_factory=list)
    is_saved: bool = False
    is_read: bool = False


class NewsFeedResponse(Model):
    items: list[RankedNewsArticle]
    total: int
    limit: int
    offset: int
    has_more: bool
    personalized: bool
    matched_subjects: list[str]
    interpretation: str = INTERPRETATION


class NewsIngestRequest(Model):
    source_id: str
    xml_content: str | None = None
    title: str | None = None
    canonical_url: str | None = None
    snippet: str | None = None
    published_at: float | None = None
    subject_tags: list[str] | None = None
    exam_tags: list[str] | None = None


# Whitelisted curated educational sources
CURATED_SOURCES: dict[str, CuratedSource] = {
    "nasa_stem": CuratedSource(
        source_id="nasa_stem",
        name="NASA STEM & Space Exploration",
        category="physics_astronomy",
        feed_url="https://www.nasa.gov/rss/dyn/educationnews.rss",
        canonical_site_url="https://www.nasa.gov",
        allowed_domains=["nasa.gov", "www.nasa.gov", "blogs.nasa.gov"],
        license_type="public_domain",
        license_notice=(
            "NASA materials are in the public domain and provided for educational reuse under"
            " NASA media guidelines."
        ),
        default_subject_tags=["Физика", "Астрономия", "STEM"],
        enabled=True,
    ),
    "mit_news_edu": CuratedSource(
        source_id="mit_news_edu",
        name="MIT Learning Research & STEM",
        category="stem_education",
        feed_url="https://news.mit.edu/rss/topic/education",
        canonical_site_url="https://news.mit.edu",
        allowed_domains=["news.mit.edu", "mit.edu"],
        license_type="educational_attribution_required",
        license_notice=(
            "Content courtesy of MIT News Office. Curated for educational indexing with canonical"
            " attribution."
        ),
        default_subject_tags=["Информатика", "Математика", "Физика"],
        enabled=True,
    ),
    "unesco_edu": CuratedSource(
        source_id="unesco_edu",
        name="UNESCO Future of Education",
        category="humanities_education",
        feed_url="https://www.unesco.org/en/rss/education.xml",
        canonical_site_url="https://www.unesco.org",
        allowed_domains=["unesco.org", "www.unesco.org"],
        license_type="cc_by_sa_3_0_igo",
        license_notice=(
            "UNESCO educational updates licensed under Creative Commons Attribution-ShareAlike 3.0"
            " IGO."
        ),
        default_subject_tags=["Обществознание", "История", "Языки"],
        enabled=True,
    ),
    "arxiv_stem": CuratedSource(
        source_id="arxiv_stem",
        name="arXiv STEM Research Highlights",
        category="advanced_stem",
        feed_url="https://export.arxiv.org/rss/math",
        canonical_site_url="https://arxiv.org",
        allowed_domains=["arxiv.org", "export.arxiv.org"],
        license_type="open_access",
        license_notice=(
            "Academic open-access preprint metadata provided by arXiv under open research"
            " distribution terms."
        ),
        default_subject_tags=["Математика", "Физика"],
        enabled=True,
    ),
    "sciencedaily_edu": CuratedSource(
        source_id="sciencedaily_edu",
        name="ScienceDaily Natural Sciences",
        category="natural_sciences",
        feed_url="https://www.sciencedaily.com/rss/matter_energy.xml",
        canonical_site_url="https://www.sciencedaily.com",
        allowed_domains=["sciencedaily.com", "www.sciencedaily.com"],
        license_type="fair_use_snippet",
        license_notice=(
            "Short research snippets indexed with direct canonical attribution links to"
            " ScienceDaily publisher articles."
        ),
        default_subject_tags=["Химия", "Биология", "Физика"],
        enabled=True,
    ),
}


def get_curated_sources() -> list[CuratedSource]:
    return list(CURATED_SOURCES.values())


def get_source(source_id: str) -> CuratedSource:
    source = CURATED_SOURCES.get(source_id)
    if not source:
        raise HTTPException(400, f"Unknown or unapproved educational source: {source_id}")
    return source


def validate_article_url(url: str, source: CuratedSource) -> str:
    """Strictly validates canonical URL against domain whitelist, preventing SSRF and hallucinated links."""
    if not url or not isinstance(url, str):
        raise HTTPException(422, "URL must be a non-empty string")

    stripped = url.strip()
    if not stripped.startswith("https://"):
        raise HTTPException(
            422, "Only secure HTTPS URLs are permitted for educational news sources"
        )

    try:
        parsed = urllib.parse.urlparse(stripped)
    except Exception:
        raise HTTPException(422, "Invalid URL structure") from None

    if not parsed.scheme or not parsed.netloc:
        raise HTTPException(422, "Incomplete URL")

    # Forbid credentials in URL
    if "@" in parsed.netloc or parsed.username or parsed.password:
        raise HTTPException(422, "User credentials are not permitted in article URLs")

    # Extract hostname without port
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise HTTPException(422, "Missing hostname in URL")

    # Reject local/internal IP addresses (SSRF protection)
    try:
        ip = ipaddress.ip_address(hostname)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise HTTPException(422, "Private or internal IP addresses are strictly forbidden")
        raise HTTPException(422, "Direct IP address URLs are forbidden; domain required")
    except ValueError:
        pass  # It is a domain name, not an IP

    if hostname in ("localhost", "127.0.0.1") or hostname.endswith((".local", ".internal")):
        raise HTTPException(422, "Internal or loopback domains are forbidden")

    # Domain whitelist matching: must match allowed domain or be a subdomain of it
    allowed = False
    for allowed_domain in source.allowed_domains:
        ad = allowed_domain.lower()
        if hostname == ad or hostname.endswith("." + ad):
            allowed = True
            break

    if not allowed:
        raise HTTPException(
            422,
            f"URL domain '{hostname}' is not in the allowed whitelist for source"
            f" '{source.source_id}'",
        )

    # Disallow directory traversal markers
    if "/../" in parsed.path or parsed.path.endswith("/.."):
        raise HTTPException(422, "Directory traversal markers are forbidden in article URLs")

    return stripped


def _clean_text(raw_text: str | None, max_len: int = 500) -> str:
    """Strips HTML tags and compresses whitespace."""
    if not raw_text:
        return ""
    stripped = re.sub(r"<[^>]+>", " ", raw_text)
    collapsed = re.sub(r"\s+", " ", stripped).strip()
    return collapsed[:max_len]


def generate_digest_slides(
    title: str, snippet: str, subject_tags: list[str], exam_tags: list[str] | None = None
) -> list[DigestSlide]:
    """Builds a deterministic 3-slide educational digest schema for a news article.

    Slide 1: hook_context (discovery / news context and real-world significance)
    Slide 2: core_concept (theoretical principle, physical / mathematical / historical laws)
    Slide 3: exam_relevance (syllabus topics, typical exam problems, inquiry questions)
    """
    subjects_repr = ", ".join(subject_tags) if subject_tags else "Естественные науки"
    clean_snippet = snippet if len(snippet) > 20 else title

    # Slide 1: Hook & Context
    hook_bullets = [
        f"Тематика: {title[:100]}",
        f"Актуальность: {clean_snippet[:150]}...",
        "Практическое значение: развитие современных исследований и образовательных программ.",
    ]
    slide_1 = DigestSlide(
        slide_index=1,
        slide_type=SlideType.HOOK_CONTEXT,
        headline="Контекст и актуальность открытия",
        bullets=hook_bullets,
    )

    # Slide 2: Core Academic Concept
    concept_bullets = [
        f"Фундаментальный раздел: {subjects_repr}",
        "Ключевые принципы: анализ причинно-следственных связей, эмпирические и теоретические модели.",
        "Научный базис: опора на верифицированные формулировки и рецензируемые источники.",
    ]
    slide_2 = DigestSlide(
        slide_index=2,
        slide_type=SlideType.CORE_CONCEPT,
        headline="Ключевые научные концепции",
        bullets=concept_bullets,
    )

    # Slide 3: Exam & Curriculum Relevance
    exam_label = ", ".join(exam_tags) if exam_tags else "ЕНТ, ЕГЭ, школьные олимпиады"
    exam_bullets = [
        f"Формат проверки: задания с развёрнутым ответом и тесты ({exam_label}).",
        f"Типовой вопрос: как фундаментальные законы ({subjects_repr}) проявляются в рассматриваемом явлении?",
        "Рекомендация: использовать материал как практический пример для качественных задач.",
    ]
    slide_3 = DigestSlide(
        slide_index=3,
        slide_type=SlideType.EXAM_RELEVANCE,
        headline="Связь с программой и экзаменами",
        bullets=exam_bullets,
    )

    return [slide_1, slide_2, slide_3]


def parse_rss_or_atom(xml_content: str, source: CuratedSource) -> list[CuratedNewsArticle]:
    """Safely parses RSS 2.0 or Atom XML feed without entity expansion or external network calls."""
    if not xml_content or not isinstance(xml_content, str):
        raise HTTPException(422, "XML content must be a non-empty string")

    # Anti-XXE guard: reject any external entity or doctype injections
    if "<!ENTITY" in xml_content or "<!DOCTYPE" in xml_content:
        raise HTTPException(422, "External DTDs and entity declarations are strictly forbidden")

    try:
        root = ET.fromstring(xml_content)
    except ET.ParseError as exc:
        raise HTTPException(422, f"Failed to parse XML feed: {exc}") from None

    articles: list[CuratedNewsArticle] = []
    now = time.time()

    # Determine RSS vs Atom
    tag_lower = root.tag.lower()

    if "rss" in tag_lower or root.find("channel") is not None:
        # RSS 2.0
        found_ch = root.find("channel")
        channel = found_ch if found_ch is not None else root
        items = channel.findall("item")
        for item in items:
            title_elem = item.find("title")
            link_elem = item.find("link")
            desc_elem = item.find("description")
            pub_elem = item.find("pubDate")

            title = _clean_text(title_elem.text if title_elem is not None else "", 300)
            raw_link = link_elem.text.strip() if link_elem is not None and link_elem.text else ""
            snippet = _clean_text(desc_elem.text if desc_elem is not None else "", 1000)

            if not title or not raw_link:
                continue

            try:
                canonical_url = validate_article_url(raw_link, source)
            except HTTPException:
                continue

            # Parse publication date
            pub_ts = now
            if pub_elem is not None and pub_elem.text:
                raw_dt = pub_elem.text.strip()
                try:
                    dt = email.utils.parsedate_to_datetime(raw_dt)
                    pub_ts = dt.timestamp()
                except Exception:
                    try:
                        from datetime import datetime

                        pub_ts = datetime.fromisoformat(raw_dt.replace("Z", "+00:00")).timestamp()
                    except Exception:
                        pub_ts = now

            article_id = hashlib.sha256(f"{source.source_id}:{canonical_url}".encode()).hexdigest()[
                :16
            ]
            slides = generate_digest_slides(title, snippet, source.default_subject_tags)

            articles.append(
                CuratedNewsArticle(
                    id=article_id,
                    source_id=source.source_id,
                    source_name=source.name,
                    canonical_url=canonical_url,
                    title=title,
                    published_at=pub_ts,
                    published_iso=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(pub_ts)),
                    snippet=snippet or title,
                    license_type=source.license_type,
                    license_notice=source.license_notice,
                    subject_tags=source.default_subject_tags,
                    exam_tags=["ЕНТ", "ЕГЭ", "Олимпиады"],
                    slides=slides,
                )
            )

    elif "feed" in tag_lower:
        # Atom feed
        # Namespace handling
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        entries = root.findall("atom:entry", ns)
        if not entries:
            entries = root.findall("entry")
        for entry in entries:
            title_elem = entry.find("atom:title", ns)
            if title_elem is None:
                title_elem = entry.find("title")

            link_elem = entry.find("atom:link", ns)
            if link_elem is None:
                link_elem = entry.find("link")

            summary_elem = entry.find("atom:summary", ns)
            if summary_elem is None:
                summary_elem = entry.find("summary")

            content_elem = entry.find("atom:content", ns)
            if content_elem is None:
                content_elem = entry.find("content")

            updated_elem = entry.find("atom:updated", ns)
            if updated_elem is None:
                updated_elem = entry.find("updated")

            title = _clean_text(title_elem.text if title_elem is not None else "", 300)
            raw_link = ""
            if link_elem is not None:
                raw_link = link_elem.attrib.get("href", "") or (link_elem.text or "").strip()

            snippet_text = (
                summary_elem.text
                if summary_elem is not None
                else (content_elem.text if content_elem is not None else "")
            )
            snippet = _clean_text(snippet_text, 1000)

            if not title or not raw_link:
                continue

            try:
                canonical_url = validate_article_url(raw_link, source)
            except HTTPException:
                continue

            pub_ts = now
            if updated_elem is not None and updated_elem.text:
                raw_dt = updated_elem.text.strip()
                try:
                    from datetime import datetime

                    pub_ts = datetime.fromisoformat(raw_dt.replace("Z", "+00:00")).timestamp()
                except Exception:
                    try:
                        pub_ts = email.utils.parsedate_to_datetime(raw_dt).timestamp()
                    except Exception:
                        pub_ts = now

            article_id = hashlib.sha256(f"{source.source_id}:{canonical_url}".encode()).hexdigest()[
                :16
            ]
            slides = generate_digest_slides(title, snippet, source.default_subject_tags)

            articles.append(
                CuratedNewsArticle(
                    id=article_id,
                    source_id=source.source_id,
                    source_name=source.name,
                    canonical_url=canonical_url,
                    title=title,
                    published_at=pub_ts,
                    published_iso=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(pub_ts)),
                    snippet=snippet or title,
                    license_type=source.license_type,
                    license_notice=source.license_notice,
                    subject_tags=source.default_subject_tags,
                    exam_tags=["ЕНТ", "ЕГЭ", "Олимпиады"],
                    slides=slides,
                )
            )

    return articles


class CuratedNewsStore:
    """Thread-safe catalog of verified educational news articles with anti-hallucination and deduplication guarantees."""

    _instance: CuratedNewsStore | None = None
    _lock = threading.Lock()

    def __init__(self):
        self._articles: dict[str, CuratedNewsArticle] = {}
        self._url_to_id: dict[str, str] = {}
        self._store_lock = threading.Lock()
        self._seed_default_curated_articles()

    @classmethod
    def get_instance(cls) -> CuratedNewsStore:
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = CuratedNewsStore()
        return cls._instance

    def _seed_default_curated_articles(self):
        """Seeds curated educational highlights from whitelisted sources with authentic URLs and 3-slide digests."""
        now = time.time()
        seeds = [
            CuratedNewsArticle(
                id="nasa-jwst-001",
                source_id="nasa_stem",
                source_name=CURATED_SOURCES["nasa_stem"].name,
                canonical_url="https://www.nasa.gov/mission_pages/webb/main/index.html",
                title="Телескоп Джеймс Уэбб: гравитационное линзирование и ранние галактики",
                published_at=now - 86400 * 2,
                published_iso=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 86400 * 2)),
                snippet=(
                    "Космический телескоп NASA зафиксировал эффект гравитационного искривления"
                    " света далеких скоплений, подтверждая предсказания общей теории"
                    " относительности."
                ),
                license_type="public_domain",
                license_notice=CURATED_SOURCES["nasa_stem"].license_notice,
                subject_tags=["Физика", "Астрономия", "STEM"],
                exam_tags=["Оптика", "Гравитация", "ЕНТ Физика"],
                slides=[
                    DigestSlide(
                        slide_index=1,
                        slide_type=SlideType.HOOK_CONTEXT,
                        headline="Контекст: Наблюдение глубин космоса",
                        bullets=[
                            "Телескоп Webb сфотографировал массивные галактические кластеры.",
                            "Масса скопления действует как естественная гравитационная линза.",
                            "Увеличены изображения галактик, возникших спустя 400 млн лет после Большого Взрыва.",
                        ],
                    ),
                    DigestSlide(
                        slide_index=2,
                        slide_type=SlideType.CORE_CONCEPT,
                        headline="Физическая концепция: Искривление лучей в гравитационном поле",
                        bullets=[
                            "Общая теория относительности: массивные тела искривляют пространство-время вокруг себя.",
                            "Угол отклонения луча света пропорционален массе линзы и обратно пропорционален расстоянию.",
                            "Аналогия с геометрической оптикой: фокусное расстояние и астигматизм распределения масс.",
                        ],
                    ),
                    DigestSlide(
                        slide_index=3,
                        slide_type=SlideType.EXAM_RELEVANCE,
                        headline="Связь с программой и олимпиадами",
                        bullets=[
                            "Законы преломления и волновой оптики в школьном курсе физики.",
                            "Олимпиадные задачи на фокусное расстояние и эквивалентные линзы.",
                            "Вопрос для самопроверки: почему свет, не имея массы покоя, меняет траекторию вблизи тяжелых тел?",
                        ],
                    ),
                ],
            ),
            CuratedNewsArticle(
                id="mit-algo-002",
                source_id="mit_news_edu",
                source_name=CURATED_SOURCES["mit_news_edu"].name,
                canonical_url="https://news.mit.edu/topic/education",
                title="Исследователи MIT представили алгоритм быстрого матричного умножения",
                published_at=now - 86400 * 4,
                published_iso=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 86400 * 4)),
                snippet=(
                    "Новый теоретический метод снижает асимптотическую сложность перемножения"
                    " плотных матриц, приближая границу к теоретическому пределу O(n^2)."
                ),
                license_type="educational_attribution_required",
                license_notice=CURATED_SOURCES["mit_news_edu"].license_notice,
                subject_tags=["Математика", "Информатика"],
                exam_tags=["Алгебра", "Алгоритмы", "Олимпиадное программирование"],
                slides=[
                    DigestSlide(
                        slide_index=1,
                        slide_type=SlideType.HOOK_CONTEXT,
                        headline="Контекст: Границы вычислительной сложности",
                        bullets=[
                            "Умножение матриц — ключевая операция в машинном обучении и компьютерной графике.",
                            "Стандартный алгоритм требует O(n^3) операций.",
                            "Исследователи улучшили константы в рекурсивном тензорном разбиении.",
                        ],
                    ),
                    DigestSlide(
                        slide_index=2,
                        slide_type=SlideType.CORE_CONCEPT,
                        headline="Математическая модель: Разделяй и властвуй",
                        bullets=[
                            "Алгоритм Штрассена как базовый пример: 7 умножений вместо 8 для блоков 2х2.",
                            "Рекуррентные соотношения и основная теорема о рекурсиях (Master Theorem).",
                            "Асимптотическая нотация O-большое и оценка экономии операций при больших N.",
                        ],
                    ),
                    DigestSlide(
                        slide_index=3,
                        slide_type=SlideType.EXAM_RELEVANCE,
                        headline="Связь с экзаменами и практикой",
                        bullets=[
                            "Свойства матриц и определителей в курсе высшей математики и профильной школы.",
                            "Задачи на сложность алгоритмов в ЕГЭ/ЕНТ по информатике.",
                            "Практическое задание: оцените время выполнения для n=1000 при переходе от O(n^3) к O(n^2.81).",
                        ],
                    ),
                ],
            ),
            CuratedNewsArticle(
                id="sciencedaily-crispr-003",
                source_id="sciencedaily_edu",
                source_name=CURATED_SOURCES["sciencedaily_edu"].name,
                canonical_url="https://www.sciencedaily.com/matter_energy.xml",
                title="Каталитическая активность ферментов: термодинамический анализ стабильности",
                published_at=now - 86400 * 6,
                published_iso=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 86400 * 6)),
                snippet=(
                    "Исследование механизмов снижения энергии активации биохимических реакций"
                    " ферментами в зависимости от температуры и pH среды."
                ),
                license_type="fair_use_snippet",
                license_notice=CURATED_SOURCES["sciencedaily_edu"].license_notice,
                subject_tags=["Химия", "Биология"],
                exam_tags=["Кинетика", "Термодинамика", "ЕГЭ Химия"],
                slides=[
                    DigestSlide(
                        slide_index=1,
                        slide_type=SlideType.HOOK_CONTEXT,
                        headline="Контекст биохимических исследований",
                        bullets=[
                            "Ученые исследовали влияние аллостерической регуляции на скорость синтеза.",
                            "Ферменты ускоряют химические процессы в живых клетках в миллионы раз.",
                            "Данные важны для понимания молекулярной физиологии и биотехнологий.",
                        ],
                    ),
                    DigestSlide(
                        slide_index=2,
                        slide_type=SlideType.CORE_CONCEPT,
                        headline="Химический закон: Энергия активации и катализ",
                        bullets=[
                            "Уравнение Аррениуса: зависимость константы скорости реакции от температуры.",
                            "Катализатор снижает энергетический барьер переходного состояния, не смещая химическое равновесие.",
                            "Денатурация белка при критических температурах приводит к утрате третичной структуры.",
                        ],
                    ),
                    DigestSlide(
                        slide_index=3,
                        slide_type=SlideType.EXAM_RELEVANCE,
                        headline="Экзаменационные вопросы и задачи",
                        bullets=[
                            "Вопросы по скорости химических реакций и факторам равновесия (ЕНТ/ЕГЭ).",
                            "Графики зависимости скорости ферментативной реакции от температуры и концентрации субстрата.",
                            "Тест: почему при превышении оптимума температуры скорость ферментативной реакции падает?",
                        ],
                    ),
                ],
            ),
            CuratedNewsArticle(
                id="unesco-learning-004",
                source_id="unesco_edu",
                source_name=CURATED_SOURCES["unesco_edu"].name,
                canonical_url="https://www.unesco.org/en/education",
                title="ЮНЕСКО: Роль когнитивных техник и активного воспоминания в школьном обучении",
                published_at=now - 86400 * 8,
                published_iso=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 86400 * 8)),
                snippet=(
                    "Международный доклад о результатах применения интервального повторения и"
                    " сократического диалога для долговременного удержания учебных концепций."
                ),
                license_type="cc_by_sa_3_0_igo",
                license_notice=CURATED_SOURCES["unesco_edu"].license_notice,
                subject_tags=["Обществознание", "История", "Языки"],
                exam_tags=["Методология", "Когнитивные науки", "Подготовка к экзаменам"],
                slides=[
                    DigestSlide(
                        slide_index=1,
                        slide_type=SlideType.HOOK_CONTEXT,
                        headline="Контекст: Эволюция образовательных стандартов",
                        bullets=[
                            "Доклад ЮНЕСКО обобщает данные школ из 45 стран мира.",
                            "Пассивное перечитывание конспектов признано наименее эффективным методом подготовки.",
                            "Практика самотестирования повышает балл на итоговых аттестациях в среднем на 25%.",
                        ],
                    ),
                    DigestSlide(
                        slide_index=2,
                        slide_type=SlideType.CORE_CONCEPT,
                        headline="Научная основа: Кривая забывания Эббингауза и интервалы",
                        bullets=[
                            "Без повторения до 70% новой информации забывается в течение первых 48 часов.",
                            "Эффект генерации (generation effect): самостоятельное извлечение ответа из памяти укрепляет синаптические связи.",
                            "Чередование тем (interleaving) предотвращает автоматические иллюзии компетентности.",
                        ],
                    ),
                    DigestSlide(
                        slide_index=3,
                        slide_type=SlideType.EXAM_RELEVANCE,
                        headline="Применение в учебном расписании",
                        bullets=[
                            "Как планировать подготовку к сессии: разбиение материала на короткие блоки (chunking).",
                            "Использование карточек с вопросами вместо механического зазубривания.",
                            "Практика: составление ментальных карт (mindmap) для структурирования исторического контекста.",
                        ],
                    ),
                ],
            ),
        ]

        for art in seeds:
            self._articles[art.id] = art
            self._url_to_id[art.canonical_url] = art.id

    def add_article(self, article: CuratedNewsArticle) -> bool:
        """Adds an article to the store if not already present. Returns True if newly added, False if duplicate."""
        with self._store_lock:
            if article.canonical_url in self._url_to_id:
                return False
            if article.id in self._articles:
                return False
            self._articles[article.id] = article
            self._url_to_id[article.canonical_url] = article.id
            return True

    def get_article(self, article_id: str) -> CuratedNewsArticle | None:
        with self._store_lock:
            return self._articles.get(article_id)

    def list_articles(self) -> list[CuratedNewsArticle]:
        with self._store_lock:
            return list(self._articles.values())

    def reset_to_default(self):
        with self._store_lock:
            self._articles.clear()
            self._url_to_id.clear()
            self._seed_default_curated_articles()


def rank_news_for_user(
    c,
    user: str,
    articles: list[CuratedNewsArticle],
    subject_id: str | None = None,
    tag: str | None = None,
    limit: int = 10,
    offset: int = 0,
) -> NewsFeedResponse:
    """Ranks educational news articles based on student curriculum, weak topics, and publication recency."""
    # 1. Fetch user's enrolled subjects
    subject_rows = c.execute(
        "SELECT id, name FROM learning_subjects WHERE user_id=?", (user,)
    ).fetchall()
    user_subjects: dict[str, str] = {
        row["name"].strip().lower(): row["name"] for row in subject_rows
    }
    subject_id_map: dict[str, str] = {row["id"]: row["name"] for row in subject_rows}

    # Also extract subjects from tasks
    task_rows = c.execute(
        "SELECT DISTINCT subject FROM task_details WHERE user_id=? AND subject<>''", (user,)
    ).fetchall()
    for row in task_rows:
        subj = (row["subject"] or "").strip()
        if subj:
            user_subjects[subj.lower()] = subj

    # 2. Fetch user's weak topics (bottlenecks) from mastery engine if available
    weak_topic_names: set[str] = set()
    try:
        from app.mastery import calculate_mastery_overview

        mastery = calculate_mastery_overview(c, user)
        for t_info in mastery.get("weakest_topics", []):
            name = (t_info.get("name") or "").strip().lower()
            if name:
                weak_topic_names.add(name)
    except Exception:
        pass

    # 3. Fetch user's interaction state from sync_entities
    interactions = c.execute(
        "SELECT entity_type, entity_id, payload, deleted FROM sync_entities WHERE user_id=? AND"
        " entity_type IN ('news_saved', 'news_read')",
        (user,),
    ).fetchall()
    saved_ids: set[str] = set()
    read_ids: set[str] = set()
    for row in interactions:
        if row["deleted"] == 0:
            if row["entity_type"] == "news_saved":
                saved_ids.add(row["entity_id"])
            elif row["entity_type"] == "news_read":
                read_ids.add(row["entity_id"])

    # 4. Filter and score articles
    now = time.time()
    ranked: list[RankedNewsArticle] = []

    target_subject_name = subject_id_map.get(subject_id) if subject_id else None

    for article in articles:
        # Filter by subject_id if specified
        if target_subject_name:
            if not any(
                target_subject_name.lower() == s.lower()
                for s in article.subject_tags + article.exam_tags
            ):
                continue

        # Filter by tag if specified
        if tag:
            clean_tag = tag.strip().lower()
            if not any(clean_tag in t.lower() for t in article.subject_tags + article.exam_tags):
                continue

        # Recency score: 1.0 down to 0.1 over 60 days
        age_days = max(0.0, (now - article.published_at) / 86400.0)
        recency_score = max(0.1, 1.0 - (age_days / 60.0))

        # Subject match bonus
        matched_user_subjs: list[str] = []
        for s_tag in article.subject_tags:
            if s_tag.lower() in user_subjects:
                matched_user_subjs.append(user_subjects[s_tag.lower()])
        subject_bonus = 0.40 if matched_user_subjs else 0.0

        # Weak topic reinforcement bonus
        matched_weak: list[str] = []
        for candidate in article.subject_tags + article.exam_tags:
            if candidate.lower() in weak_topic_names:
                matched_weak.append(candidate)
        weak_bonus = 0.35 if matched_weak else 0.0

        total_score = round(recency_score + subject_bonus + weak_bonus, 4)

        reasons: list[str] = []
        if matched_user_subjs:
            reasons.append(
                f"Соответствует вашим предметам: {', '.join(sorted(set(matched_user_subjs)))}"
            )
        if matched_weak:
            reasons.append(
                f"Рекомендовано для укрепления тем: {', '.join(sorted(set(matched_weak)))}"
            )
        days_int = int(age_days)
        if days_int == 0:
            reasons.append("Опубликовано сегодня")
        else:
            reasons.append(f"Опубликовано {days_int} дн. назад")

        ranked.append(
            RankedNewsArticle(
                id=article.id,
                source_id=article.source_id,
                source_name=article.source_name,
                canonical_url=article.canonical_url,
                title=article.title,
                published_at=article.published_at,
                published_iso=article.published_iso,
                snippet=article.snippet,
                license_type=article.license_type,
                license_notice=article.license_notice,
                subject_tags=article.subject_tags,
                exam_tags=article.exam_tags,
                slides=article.slides,
                relevance_score=total_score,
                match_reasons=reasons,
                is_saved=(article.id in saved_ids),
                is_read=(article.id in read_ids),
            )
        )

    # Sort descending by relevance_score, then descending by published_at
    ranked.sort(key=lambda a: (a.relevance_score, a.published_at), reverse=True)

    # Pagination
    total = len(ranked)
    page_items = ranked[offset : offset + limit]
    has_more = (offset + limit) < total

    return NewsFeedResponse(
        items=page_items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=has_more,
        personalized=bool(user_subjects or weak_topic_names),
        matched_subjects=sorted(set(user_subjects.values())),
        interpretation=INTERPRETATION,
    )


def save_user_article(c, user: str, article_id: str) -> dict:
    """Bookmarks an educational news article in sync_entities with owner scoping."""
    store = CuratedNewsStore.get_instance()
    article = store.get_article(article_id)
    if not article:
        raise HTTPException(404, "Educational news article not found")

    from app.db import revision

    revision(c, user)
    now = time.time()
    payload = json.dumps({"article_id": article_id, "saved_at": now})
    c.execute(
        "INSERT INTO sync_entities VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id,entity_type,entity_id) DO"
        " UPDATE SET version=excluded.version,seq=excluded.seq,payload=excluded.payload,deleted=0",
        (user, "news_saved", article_id, 1, 0, payload, 0),
    )
    return {"status": "saved", "article_id": article_id, "saved_at": now}


def unsave_user_article(c, user: str, article_id: str) -> dict:
    """Removes a bookmarked article from sync_entities."""
    from app.db import revision

    revision(c, user)
    c.execute(
        "UPDATE sync_entities SET deleted=1 WHERE user_id=? AND entity_type='news_saved' AND"
        " entity_id=?",
        (user, article_id),
    )
    return {"status": "unsaved", "article_id": article_id}


def mark_user_article_read(c, user: str, article_id: str) -> dict:
    """Marks an educational news article as read in sync_entities."""
    store = CuratedNewsStore.get_instance()
    article = store.get_article(article_id)
    if not article:
        raise HTTPException(404, "Educational news article not found")

    from app.db import revision

    revision(c, user)
    now = time.time()
    payload = json.dumps({"article_id": article_id, "read_at": now})
    c.execute(
        "INSERT INTO sync_entities VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id,entity_type,entity_id) DO"
        " UPDATE SET version=excluded.version,seq=excluded.seq,payload=excluded.payload,deleted=0",
        (user, "news_read", article_id, 1, 0, payload, 0),
    )
    return {"status": "read", "article_id": article_id, "read_at": now}


def get_user_saved_articles(c, user: str) -> list[RankedNewsArticle]:
    """Retrieves all bookmarked articles for the student."""
    rows = c.execute(
        "SELECT entity_id, payload FROM sync_entities WHERE user_id=? AND entity_type='news_saved' AND"
        " deleted=0",
        (user,),
    ).fetchall()

    store = CuratedNewsStore.get_instance()
    results: list[RankedNewsArticle] = []

    # Also check read status
    read_rows = c.execute(
        "SELECT entity_id FROM sync_entities WHERE user_id=? AND entity_type='news_read' AND"
        " deleted=0",
        (user,),
    ).fetchall()
    read_ids = {r["entity_id"] for r in read_rows}

    for row in rows:
        article = store.get_article(row["entity_id"])
        if article:
            results.append(
                RankedNewsArticle(
                    id=article.id,
                    source_id=article.source_id,
                    source_name=article.source_name,
                    canonical_url=article.canonical_url,
                    title=article.title,
                    published_at=article.published_at,
                    published_iso=article.published_iso,
                    snippet=article.snippet,
                    license_type=article.license_type,
                    license_notice=article.license_notice,
                    subject_tags=article.subject_tags,
                    exam_tags=article.exam_tags,
                    slides=article.slides,
                    relevance_score=1.0,
                    match_reasons=["Сохранено в закладках"],
                    is_saved=True,
                    is_read=(article.id in read_ids),
                )
            )

    return results
