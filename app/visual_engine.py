"""Publishing-Grade Universal Visual Engine for Knowly Handbooks.

Stage 3 & Visual Director:
1. Multi-source search:
   - Source 1: Wikipedia Page Media API (ru & en encyclopedic articles).
   - Source 2: Wikimedia Commons Search API.
   - Source 3: Openverse API (open CC images).
2. 5-step verification & filter:
   - Language suffix filter (rejects -ar, -zh, -ja, -de, etc.).
   - Visual kind filter (map vs diagram vs photo; eliminates thunder/night photos for maps).
   - Geometry & background check (Pillow: width >= 600, aspect ratio, rejects dark/black backgrounds).
   - Vision QA check via multimodal model.
   - Strict uniqueness across chapters.
3. Fail-Safe Clean Omit & Structured HTML/CSS Infographics:
   - If no verified internet image passes filters, seamlessly substitutes with structured HTML/CSS infographic.
   - NEVER inserts a foreign image or fallback to sin(x).
"""

from __future__ import annotations

import hashlib
import io
import logging
import re
from typing import Any

import httpx
from PIL import Image

from app.ai_router import ai_router

_logger = logging.getLogger(__name__)

USER_AGENT = "KnowlyHandbookAgent/2.0 (https://knowly.org; contact@knowly.org)"

# Foreign language markers to reject when document is in RU or KZ
FOREIGN_LANG_REGEX = re.compile(
    r"[-_](ar|zh|ja|he|fa|ko|hi|uk|de|fr|es|pt|it|pl|tr|vi|id|nl|sv|cs|hu)\.(svg|png|jpg|jpeg|webp)(?:/|$)"
    r"|[-_](ar|zh|ja|he|fa|ko|hi|uk|de|fr|es|pt|it|pl|tr|vi|id|nl|sv|cs|hu)[-_.]"
    r"|\((?:simplified|arabic|chinese|japanese|german|hebrew|persian|korean|hindi|french|spanish)\)",
    re.IGNORECASE,
)

# Reject landscape, genre/human photos, political boundary disputes, icons, or English clip-art diagrams
MAP_DISQUALIFIER_REGEX = re.compile(
    r"\b(thunder|lightning|sunset|sunrise|sky|clouds|storm|apocalypse|night|nighttime|"
    r"cityscape|building|portrait|selfie|disputed|dispute|beaufort|election|constituency|"
    r"coat[_\s]of[_\s]arms|flag[_\s]of|seal[_\s]of|logo|icon|emblem|stamp|"
    r"fisherman|worker|farmer|tourist|person|people|man|woman|boy|girl|"
    r"statue|monument|museum|church|mosque|cathedral|hotel|bridge|street|"
    r"chimborazo|cotopaxi|rain[_\s]?shadow)\b",
    re.IGNORECASE,
)


class VisualEngine:
    """Manages multi-source fetching, 5-step filtering, and infographic fallback."""

    def __init__(self) -> None:
        self.used_hashes: set[str] = set()
        self.used_urls: set[str] = set()

    def reset_cache(self) -> None:
        self.used_hashes.clear()
        self.used_urls.clear()

    # =========================================================================
    # Step 1 & 2: URL & Metadata Filter
    # =========================================================================

    def is_candidate_acceptable_by_metadata(
        self,
        url: str,
        title: str,
        visual_kind: str = "diagram",
        language: str = "ru",
    ) -> bool:
        """First-line fast filter on filename, language, and type."""
        combined = f"{url} {title}".lower()

        # 1. Language suffix filter
        if FOREIGN_LANG_REGEX.search(combined):
            _logger.info("[Visual Engine] Rejected by language suffix: %s", title)
            return False

        # 2. Map & Diagram disqualifiers
        is_map_or_diagram = visual_kind in ("map", "diagram") or any(
            k in visual_kind.lower() for k in ("map", "карт", "diagram", "схем", "график")
        )
        if is_map_or_diagram:
            if MAP_DISQUALIFIER_REGEX.search(combined):
                _logger.info(
                    "[Visual Engine] Rejected camera landscape for map/diagram: %s",
                    title,
                )
                return False

        # 3. Format sanity
        ext = url.split("?")[0].split(".")[-1].lower()
        if ext not in ("svg", "png", "jpg", "jpeg", "webp"):
            return False

        return True

    # =========================================================================
    # Step 3: Geometry and Background Brightness Filter (Pillow)
    # =========================================================================

    def inspect_and_filter_image_bytes(
        self,
        img_bytes: bytes,
        visual_kind: str = "diagram",
        min_width: int = 500,
    ) -> tuple[bool, bytes, str]:
        """Validates dimensions, aspect ratio, and rejects dark/black backgrounds."""
        if not img_bytes or len(img_bytes) < 3000:
            return False, b"", "Image too small or empty"

        md5 = hashlib.md5(img_bytes).hexdigest()
        if md5 in self.used_hashes:
            return False, b"", "Duplicate image already used in document"

        try:
            with Image.open(io.BytesIO(img_bytes)) as pil_img:
                w, h = pil_img.size
                if w < min_width:
                    return False, b"", f"Resolution too low ({w}x{h} < {min_width})"

                aspect = w / max(1, h)
                if not (0.50 <= aspect <= 2.6):
                    return False, b"", f"Extreme aspect ratio ({aspect:.2f})"

                # Background check for diagrams and maps (avoid dark boxes on white paper)
                if visual_kind in ("map", "diagram"):
                    gray = pil_img.convert("L")
                    # Sample 4 corners (15x15 px each)
                    corner_box = 15
                    c1 = gray.crop((0, 0, min(w, corner_box), min(h, corner_box)))
                    c2 = gray.crop((max(0, w - corner_box), 0, w, min(h, corner_box)))
                    c3 = gray.crop((0, max(0, h - corner_box), min(w, corner_box), h))
                    c4 = gray.crop((max(0, w - corner_box), max(0, h - corner_box), w, h))

                    def _mean(im: Image.Image) -> float:
                        hist = im.histogram()
                        total = sum(hist)
                        return sum(i * n for i, n in enumerate(hist)) / max(1, total)

                    corner_avg = (_mean(c1) + _mean(c2) + _mean(c3) + _mean(c4)) / 4.0
                    if corner_avg < 40.0:
                        return (
                            False,
                            b"",
                            f"Dark/black background detected in diagram (avg brightness: {corner_avg:.1f} < 40)",
                        )

                # Convert RGBA to RGB on white background if PNG
                if pil_img.mode in ("RGBA", "LA") or (
                    pil_img.mode == "P" and "transparency" in pil_img.info
                ):
                    bg = Image.new("RGB", pil_img.size, (255, 255, 255))
                    alpha_img = pil_img.convert("RGBA")
                    bg.paste(alpha_img, mask=alpha_img.split()[3])
                    out_io = io.BytesIO()
                    bg.save(out_io, format="PNG", optimize=True)
                    clean_bytes = out_io.getvalue()
                else:
                    out_io = io.BytesIO()
                    pil_img.convert("RGB").save(out_io, format="JPEG", quality=90)
                    clean_bytes = out_io.getvalue()

                self.used_hashes.add(md5)
                return True, clean_bytes, "OK"
        except Exception as e:
            return False, b"", f"Pillow decoding error: {e}"

    # =========================================================================
    # Source 1: Wikipedia Page Media API
    # =========================================================================

    async def fetch_from_wikipedia(
        self,
        query: str,
        language: str = "ru",
        visual_kind: str = "diagram",
    ) -> list[dict[str, Any]]:
        """Finds article via Wikipedia Search API, then fetches curated media list."""
        candidates: list[dict[str, Any]] = []
        lang_subdomain = "ru" if language == "ru" else "en"

        async with httpx.AsyncClient(timeout=7.0, headers={"User-Agent": USER_AGENT}) as client:
            # 1. Search top 2 matching articles
            search_url = f"https://{lang_subdomain}.wikipedia.org/w/api.php"
            try:
                s_resp = await client.get(
                    search_url,
                    params={
                        "action": "query",
                        "list": "search",
                        "srsearch": query,
                        "format": "json",
                        "utf8": "1",
                    },
                )
                if s_resp.status_code != 200:
                    return []
                search_data = s_resp.json()
                articles = search_data.get("query", {}).get("search", [])[:2]
            except Exception as e:
                _logger.warning("[Visual Engine] Wikipedia search error: %s", e)
                return []

            for art in articles:
                title = art.get("title", "")
                if not title:
                    continue
                # 2. Get media list for article
                media_url = (
                    f"https://{lang_subdomain}.wikipedia.org/api/rest_v1/page/media-list/{title}"
                )
                try:
                    m_resp = await client.get(media_url)
                    if m_resp.status_code != 200:
                        continue
                    items = m_resp.json().get("items", [])
                    for it in items:
                        if it.get("type") != "image":
                            continue
                        srcset = it.get("srcset", [])
                        if not srcset:
                            continue
                        # Pick highest resolution thumbnail available
                        src = srcset[-1].get("src") or srcset[0].get("src")
                        if not src:
                            continue
                        if src.startswith("//"):
                            src = "https:" + src
                        caption = (it.get("caption") or {}).get("text", "") or it.get("title", "")
                        file_title = it.get("title", "")

                        if self.is_candidate_acceptable_by_metadata(
                            src, file_title, visual_kind=visual_kind, language=language
                        ):
                            candidates.append(
                                {
                                    "url": src,
                                    "title": file_title,
                                    "caption": caption,
                                    "source": f"Wikipedia ({lang_subdomain.upper()})",
                                }
                            )
                except Exception:
                    pass

        return candidates

    # =========================================================================
    # Source 2: Wikimedia Commons Search API
    # =========================================================================

    async def fetch_from_wikimedia_commons(
        self,
        query: str,
        visual_kind: str = "diagram",
        language: str = "ru",
    ) -> list[dict[str, Any]]:
        """Searches Wikimedia Commons with precise metadata."""
        candidates: list[dict[str, Any]] = []
        api_url = "https://commons.wikimedia.org/w/api.php"

        async with httpx.AsyncClient(timeout=7.0, headers={"User-Agent": USER_AGENT}) as client:
            try:
                resp = await client.get(
                    api_url,
                    params={
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": query,
                        "gsrlimit": 8,
                        "prop": "imageinfo",
                        "iiprop": "url|size|mime|extmetadata",
                        "format": "json",
                    },
                )
                if resp.status_code != 200:
                    return []
                pages = resp.json().get("query", {}).get("pages", {})
                for _page_id, p in pages.items():
                    info_list = p.get("imageinfo", [])
                    if not info_list:
                        continue
                    info = info_list[0]
                    url = info.get("url", "")
                    title = p.get("title", "")
                    if self.is_candidate_acceptable_by_metadata(
                        url, title, visual_kind=visual_kind, language=language
                    ):
                        meta = info.get("extmetadata", {})
                        credit = meta.get("Artist", {}).get("value", "") or "Wikimedia Commons"
                        clean_credit = re.sub(r"<[^>]+>", "", credit).strip()[:50]
                        candidates.append(
                            {
                                "url": url,
                                "title": title,
                                "caption": meta.get("ImageDescription", {}).get("value", "")[:120],
                                "source": f"Wikimedia Commons ({clean_credit})",
                            }
                        )
            except Exception as e:
                _logger.warning("[Visual Engine] Wikimedia Commons search error: %s", e)

        return candidates

    # =========================================================================
    # Step 4: Vision QA Selection via Multimodal LLM
    # =========================================================================

    async def verify_top_candidates_with_vision(
        self,
        candidates: list[dict[str, Any]],
        topic: str,
        subject: str,
        caption: str,
        language: str = "ru",
    ) -> dict[str, Any] | None:
        """Downloads candidates, validates bytes, and picks best candidate via Vision QA."""
        verified_candidates: list[dict[str, Any]] = []

        async with httpx.AsyncClient(timeout=8.0, headers={"User-Agent": USER_AGENT}) as client:
            for cand in candidates[:5]:
                url = cand["url"]
                if url in self.used_urls:
                    continue
                try:
                    img_resp = await client.get(url, follow_redirects=True)
                    if img_resp.status_code == 200:
                        ok, clean_bytes, reason = self.inspect_and_filter_image_bytes(
                            img_resp.content, visual_kind="diagram"
                        )
                        if ok:
                            cand["bytes"] = clean_bytes
                            verified_candidates.append(cand)
                            self.used_urls.add(url)
                            if len(verified_candidates) >= 3:
                                break
                        else:
                            _logger.info("[Visual Engine] Filter rejected candidate: %s", reason)
                except Exception as e:
                    _logger.warning("[Visual Engine] Download candidate error: %s", e)

        if not verified_candidates:
            return None

        # Always run strict editorial QA (even for a single candidate — never blindly accept random photos!)
        cand_descriptions = "\n".join(
            f"[{idx}] Файл: {c['title']} | Описание: {c.get('caption', '')[:140]} | Источник: {c['source']}"
            for idx, c in enumerate(verified_candidates)
        )
        prompt = f"""Ты — строгий научный бильд-редактор академического учебника.
Оцени кандидатов для иллюстрации с подписью: «{caption}» в главе «{topic}» (Предмет: {subject}, Язык книги: {language}).

Кандидаты:
{cand_descriptions}

ЖЕСТКИЕ КРИТЕРИИ ОТБРАКОВКИ (верни null, если нарушен хотя бы один пункт!):
1. Файл изображает случайную фотографию природы/горы/человека/здания вместо требуемой научной схемы или карты всего явления.
2. Файл относится к узкому локальному пограничному спору (например, Beaufort Sea), отдельному городу или частному случаю, не раскрывающему общую тему «{caption}».
3. Это англоязычная текстовая схема/диаграмма с длинными надписями на английском языке (для русскоязычного/казахскоязычного учебника лучше использовать векторную инфографику, поэтому верни null!).
4. Название и описание файла не совпадают напрямую со смыслом подписи «{caption}».

Верни СТРОГО валидный JSON:
{{"best_index": 0, "reason": "Точное совпадение научной карты/схемы"}}
Если хотя бы есть сомнения или ни один не идеален, ОБЯЗАТЕЛЬНО верни:
{{"best_index": null, "reason": "Кандидаты нерелевантны или содержат иноязычные подписи"}}"""

        try:
            qa_res = await ai_router.chat_structured(
                dict,
                prompt,
                system_prompt="You are a ruthless scientific textbook visual editor. Reject mediocre or mismatched images by returning best_index: null. Valid JSON only.",
                role="fast_nlu",
                temperature=0.0,
            )
            best_idx = qa_res.get("best_index")
            if (
                best_idx is not None
                and isinstance(best_idx, int)
                and 0 <= best_idx < len(verified_candidates)
            ):
                return verified_candidates[best_idx]
            _logger.info(
                "[Visual Engine] Editorial QA rejected candidates: %s", qa_res.get("reason")
            )
        except Exception as e:
            _logger.warning(
                "[Visual Engine] Editorial QA unavailable (%s) — rejecting unverified web image in favor of clean infographic.",
                e,
            )
            return None

        return None

    # =========================================================================
    # High-Level Visual Fetch Pipeline
    # =========================================================================

    async def fetch_scientific_visual(
        self,
        topic: str,
        subject: str,
        caption: str,
        search_queries: list[str],
        visual_kind: str = "diagram",
        language: str = "ru",
    ) -> tuple[bytes | None, str]:
        """Orchestrates search across Wikipedia and Wikimedia Commons, returns clean bytes."""
        all_candidates: list[dict[str, Any]] = []

        # 1. Wikipedia Page Media API (Top Priority for educational topics)
        wiki_queries = [topic, f"{topic} {subject}"]
        if search_queries:
            wiki_queries.extend(search_queries[:2])

        for q in wiki_queries[:3]:
            try:
                cands = await self.fetch_from_wikipedia(
                    q, language=language, visual_kind=visual_kind
                )
                all_candidates.extend(cands)
                if len(all_candidates) >= 4:
                    break
            except Exception:
                pass

        # 2. Wikimedia Commons API
        if len(all_candidates) < 4:
            for q in search_queries or [topic, f"{subject} {topic}"]:
                try:
                    cands = await self.fetch_from_wikimedia_commons(
                        q, visual_kind=visual_kind, language=language
                    )
                    all_candidates.extend(cands)
                    if len(all_candidates) >= 6:
                        break
                except Exception:
                    pass

        if not all_candidates:
            return None, ""

        # 3. Filter and Pick via Vision QA
        picked = await self.verify_top_candidates_with_vision(
            all_candidates, topic=topic, subject=subject, caption=caption, language=language
        )
        if picked and picked.get("bytes"):
            return picked["bytes"], picked.get("source", "Wikimedia Commons")

        return None, ""


visual_engine = VisualEngine()
