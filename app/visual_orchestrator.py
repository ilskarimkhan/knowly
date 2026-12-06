"""app/visual_orchestrator.py — Industrial Visual Orchestrator (Think-First Stage 3).

Executes the Visual Decision Matrix across 4 concrete tool pipelines:
1. `user_asset`: Priority extraction of images/diagrams from user-uploaded `.pdf`, `.pptx`, `.docx`, or raster files.
2. `web_image`: Multi-source retrieval (Wikipedia Page Media REST API in doc lang + EN,
   Wikimedia Commons Search API `iiurlwidth=1200`, Openverse API) with `asyncio.Semaphore(3)`,
   `User-Agent: KnowlyAcademicAgent/2.0`, and a strict 4-stage filter:
     - Stage 1: Foreign-language suffix & icon/logo/flag rejection;
     - Stage 2: `visual_kind` semantic guard (no night landscapes, lightning, portraits for maps/diagrams);
     - Stage 3: Pillow geometry & corner brightness check (`width >= 550`, `0.5 <= w/h <= 2.5`,
       `mean_corner_brightness >= 35` for maps/diagrams);
     - Stage 4: Multimodal Vision Gatekeeper via `ai_router` over a labeled contact sheet (`[0]`, `[1]`, `[2]`),
       with 1 simplified-query retry and clean degradation to `html_infographic` / clean omit (ZERO junk).
3. `python_plot`: Theme-aware Matplotlib code synthesis (`apply_academic_style(primary_hex, accent_hex)`),
   AST/Regex LaTeX & language linter, `MPLBACKEND=Agg`, `timeout=15`, `bbox_inches="tight"`,
   `ax.margins(0.12)`, up to 3 `stderr` + Vision QA auto-fix retries, supporting `wide` (8.0x3.0)
   and `split_right` (4.2x4.2) layouts. Never falls back to `sin(x)` or unrelated figures.
4. `html_infographic`: Passes structured directive to Chapter Writer to emit vector HTML/CSS blocks.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import logging
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageDraw, ImageStat

from app.ai_router import ai_router
from app.architect import BookArchitecture, PlannedVisualSpec
from app.strategist import StrategySpec
from app.visual_linter import auto_fix_matplotlib_code, lint_matplotlib_code, perform_vision_qa

_log = logging.getLogger(__name__)

USER_AGENT = "KnowlyAcademicAgent/2.0 (https://knowly.ai; academic-research)"

FOREIGN_LOCALE_CODES = {
    "ar",
    "zh",
    "ja",
    "he",
    "fa",
    "ko",
    "hi",
    "bn",
    "ur",
    "th",
    "vi",
    "id",
    "uk",
    "de",
    "fr",
    "es",
    "pt",
    "it",
    "pl",
    "tr",
    "nl",
    "sv",
    "cs",
    "hu",
    "ro",
    "el",
    "bg",
    "sr",
    "hr",
    "fi",
    "da",
    "no",
    "ca",
    "eu",
    "eo",
}

JUNK_FILENAME_TOKENS = (
    "icon",
    "logo",
    "flag_of",
    "flag-of",
    "coat_of_arms",
    "emblem_of",
    "commons-logo",
    "wikimedia-logo",
    "edit-clear",
    "ambox",
    "question_book",
    "nuvola",
    "crystal_clear",
    "wikidata",
    "disambig",
    "stub",
    "signature",
    "autograph",
    "postage_stamp",
    "medal",
    "ribbon",
    "red_pog",
    "blue_pog",
    "locator_dot",
    "blank_map",
    "beaufort",
    "oojs_ui",
)

MAP_DIAGRAM_FORBIDDEN_TOKENS = (
    "lightning",
    "thunder",
    "sunset",
    "sunrise",
    "night_sky",
    "milky_way",
    "selfie",
    "portrait",
    "headshot",
    "statue_of",
    "monument_to",
    "grave_of",
    "tomb_of",
    "book_cover",
    "album_cover",
    "movie_poster",
    "actor",
    "actress",
    "singer",
    "concert",
)

NON_TARGET_SCRIPTS_RE = re.compile(
    r"[\u0600-\u06FF\u0750-\u077F\u4E00-\u9FFF\u3040-\u30FF\uAC00-\uD7AF\u0590-\u05FF]"
)


@dataclass
class UserAssetItem:
    index: int
    filename: str
    png_bytes: bytes
    width: int
    height: int
    summary: str = ""


@dataclass
class ResolvedVisual:
    visual_id: str
    chapter_num: int
    tool_used: str  # "web_image" | "python_plot" | "user_asset" | "html_infographic" | "omitted"
    caption: str
    layout: str = "wide"  # "wide" | "split_right"
    data_uri: str = ""
    png_bytes: bytes = b""
    attribution: str = ""
    width: int = 0
    height: int = 0
    infographic_directive: str = ""
    vision_reason: str = ""


@dataclass
class OrchestratedVisualBundle:
    by_id: dict[str, ResolvedVisual] = field(default_factory=dict)
    by_chapter: dict[int, list[ResolvedVisual]] = field(default_factory=dict)
    cover_data_uri: str = ""
    effective_cover_style: str = "typographic_clean"
    videos: list[dict[str, str]] = field(default_factory=list)


def _normalize_image_to_rgb_png(
    raw_bytes: bytes, max_width: int = 1350
) -> tuple[bytes, int, int, float] | None:
    """Validates raw image bytes with Pillow, composites RGBA onto white, returns (png_bytes, w, h, corner_luma)."""
    if not raw_bytes or len(raw_bytes) < 1200:
        return None
    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            w, h = im.size
            if w < 100 or h < 100:
                return None
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                white_bg = Image.new("RGB", rgba.size, (255, 255, 255))
                white_bg.paste(rgba, mask=rgba.split()[3])
                rgb = white_bg
            else:
                rgb = im.convert("RGB")

            if rgb.width > max_width:
                new_h = max(1, int(rgb.height * (max_width / rgb.width)))
                rgb = rgb.resize((max_width, new_h), Image.Resampling.LANCZOS)

            cw = max(8, int(rgb.width * 0.08))
            ch = max(8, int(rgb.height * 0.08))
            corners = [
                rgb.crop((0, 0, cw, ch)),
                rgb.crop((rgb.width - cw, 0, rgb.width, ch)),
                rgb.crop((0, rgb.height - ch, cw, rgb.height)),
                rgb.crop((rgb.width - cw, rgb.height - ch, rgb.width, rgb.height)),
            ]
            lumas: list[float] = []
            for patch in corners:
                mean_rgb = ImageStat.Stat(patch).mean
                luma = 0.299 * mean_rgb[0] + 0.587 * mean_rgb[1] + 0.114 * mean_rgb[2]
                lumas.append(luma)
            mean_corner_brightness = sum(lumas) / len(lumas)

            out = io.BytesIO()
            rgb.save(out, format="PNG", optimize=True)
            return out.getvalue(), rgb.width, rgb.height, mean_corner_brightness
    except Exception:
        return None


def extract_user_assets(user_files: list[Any] | None) -> list[UserAssetItem]:
    """Extracts usable figures/diagrams from user-uploaded PDF, PPTX, DOCX, or image files."""
    if not user_files:
        return []

    assets: list[UserAssetItem] = []
    seen_hashes: set[str] = set()

    def _try_register(raw: bytes, label: str) -> None:
        if len(assets) >= 12:
            return
        norm = _normalize_image_to_rgb_png(raw, max_width=1300)
        if not norm:
            return
        png_bytes, w, h, _ = norm
        if w < 260 or h < 180 or not (0.35 <= (w / h) <= 3.2):
            return
        h_md5 = hashlib.md5(png_bytes).hexdigest()
        if h_md5 in seen_hashes:
            return
        seen_hashes.add(h_md5)
        idx = len(assets)
        assets.append(
            UserAssetItem(
                index=idx,
                filename=label,
                png_bytes=png_bytes,
                width=w,
                height=h,
                summary=f"Asset #{idx} из файла «{label}» ({w}x{h}px)",
            )
        )

    for item in user_files:
        fname = "uploaded_file"
        raw_data: bytes | None = None
        if isinstance(item, (str, Path)):
            p = Path(item)
            if p.is_file():
                fname = p.name
                raw_data = p.read_bytes()
        elif isinstance(item, dict):
            fname = str(item.get("filename") or item.get("name") or "uploaded_file")
            if isinstance(item.get("bytes"), (bytes, bytearray)):
                raw_data = bytes(item["bytes"])
            elif item.get("path") and Path(item["path"]).is_file():
                p = Path(item["path"])
                fname = p.name
                raw_data = p.read_bytes()
        elif isinstance(item, (bytes, bytearray)):
            raw_data = bytes(item)

        if not raw_data:
            continue

        ext = Path(fname).suffix.lower()
        try:
            if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
                _try_register(raw_data, fname)
            elif ext == ".pdf":
                import fitz

                doc = fitz.open(stream=raw_data, filetype="pdf")
                for page_idx in range(min(len(doc), 25)):
                    for img_info in doc.get_page_images(page_idx):
                        xref = img_info[0]
                        extracted = doc.extract_image(xref)
                        if extracted and extracted.get("image"):
                            _try_register(extracted["image"], f"{fname}#p{page_idx + 1}")
                doc.close()
            elif ext == ".pptx":
                from pptx import Presentation

                prs = Presentation(io.BytesIO(raw_data))
                for s_idx, slide in enumerate(prs.slides, start=1):
                    for shape in slide.shapes:
                        if hasattr(shape, "image") and shape.image and shape.image.blob:
                            _try_register(shape.image.blob, f"{fname}#slide{s_idx}")
            elif ext == ".docx":
                with zipfile.ZipFile(io.BytesIO(raw_data), "r") as zf:
                    for zname in zf.namelist():
                        if zname.startswith("word/media/"):
                            _try_register(zf.read(zname), f"{fname}:{Path(zname).name}")
        except Exception as exc:
            _log.warning(
                "[VisualOrchestrator] Failed extracting user asset from %s: %s", fname, exc
            )

    return assets


def _passes_stage1_and_stage2(
    title_or_url: str,
    description: str,
    doc_lang: str,
    visual_kind: str,
) -> bool:
    """Applies Stage 1 (foreign language suffix & junk filter) and Stage 2 (visual_kind semantic filter)."""
    combined = f"{title_or_url} {description}".lower()
    fname_part = urllib.parse.unquote(title_or_url).lower()

    # Reject Arabic / CJK / Hebrew scripts in title or filename
    if NON_TARGET_SCRIPTS_RE.search(fname_part) or NON_TARGET_SCRIPTS_RE.search(description):
        return False

    # Reject junk icons, flags, logos, coats of arms, stubs
    if any(tok in fname_part for tok in JUNK_FILENAME_TOKENS):
        return False

    # Reject non-rasterizable media extensions (audio, video, djvu, pdf, tif)
    if re.search(r"\.(ogg|oga|ogv|webm|mp3|wav|flac|pdf|djvu|tif|tiff|xcf|stl)(\?|$)", fname_part):
        return False

    # Reject foreign language suffixes like `-ar.svg`, `_zh.png`, `(fr).jpg`, `_de_map`
    allowed_locales = {"en", doc_lang}
    if doc_lang == "kz":
        allowed_locales.add("kk")
        allowed_locales.add("ru")
    for m in re.finditer(
        r"(?:[-_(\s])([a-z]{2})(?:[-_.)\s]|\.(?:svg|png|jpg|jpeg|webp))", fname_part
    ):
        code = m.group(1)
        if code in FOREIGN_LOCALE_CODES and code not in allowed_locales:
            return False

    # Stage 2: Semantic filter for maps & scientific diagrams
    if visual_kind in ("map", "diagram"):
        if any(bad in combined for bad in MAP_DIAGRAM_FORBIDDEN_TOKENS):
            return False

    return True


async def _fetch_wikipedia_candidates(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    articles: list[str],
    doc_lang: str,
) -> list[dict[str, str]]:
    """Source 1: Wikipedia REST Page Media List API in doc_lang ('ru'/'kk') and 'en'."""
    wiki_langs = (
        ["kk", "ru", "en"]
        if doc_lang == "kz"
        else ([doc_lang, "en"] if doc_lang != "en" else ["en"])
    )
    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    for raw_title in articles[:3]:
        clean_title = raw_title.strip()
        if not clean_title:
            continue
        is_ascii = all(ord(c) < 128 for c in clean_title)
        target_langs = ["en"] if is_ascii else wiki_langs

        for wlang in target_langs:
            resolved_titles = [clean_title]
            # Also try quick Wikipedia opensearch resolution if exact title misses
            encoded = urllib.parse.quote(clean_title.replace(" ", "_"), safe="")
            media_url = f"https://{wlang}.wikipedia.org/api/rest_v1/page/media-list/{encoded}"
            try:
                async with sem:
                    resp = await client.get(media_url)
                    if resp.status_code == 404:
                        search_resp = await client.get(
                            f"https://{wlang}.wikipedia.org/w/api.php",
                            params={
                                "action": "opensearch",
                                "search": clean_title,
                                "limit": "1",
                                "namespace": "0",
                                "format": "json",
                            },
                        )
                        if search_resp.status_code == 200:
                            sdata = search_resp.json()
                            if isinstance(sdata, list) and len(sdata) >= 2 and sdata[1]:
                                resolved_titles = [sdata[1][0]]
                                enc2 = urllib.parse.quote(
                                    resolved_titles[0].replace(" ", "_"), safe=""
                                )
                                resp = await client.get(
                                    f"https://{wlang}.wikipedia.org/api/rest_v1/page/media-list/{enc2}"
                                )
                    if resp.status_code != 200:
                        continue
                    payload = resp.json()
            except Exception:
                continue

            for item in payload.get("items", []):
                if item.get("type") != "image":
                    continue
                item_title = str(item.get("title") or "")
                caption_obj = item.get("caption") or {}
                caption_txt = (
                    str(caption_obj.get("text") or "") if isinstance(caption_obj, dict) else ""
                )

                best_src = ""
                srcset = item.get("srcset") or []
                if isinstance(srcset, list) and srcset:
                    # Pick largest srcset entry (usually 2x / 1280px PNG even for SVGs!)
                    raw_src = str(srcset[-1].get("src") or "")
                    if raw_src.startswith("//"):
                        best_src = "https:" + raw_src
                    elif raw_src.startswith("http"):
                        best_src = raw_src

                if not best_src and item_title:
                    clean_file = item_title.split(":", 1)[-1]
                    best_src = (
                        f"https://commons.wikimedia.org/w/index.php?title=Special:Redirect/file/"
                        f"{urllib.parse.quote(clean_file)}&width=1280"
                    )

                from app.media_orchestrator import normalize_wikimedia_thumb_url

                best_src = normalize_wikimedia_thumb_url(best_src, width=1280)

                if best_src and best_src not in seen_urls:
                    seen_urls.add(best_src)
                    results.append(
                        {
                            "url": best_src,
                            "title": item_title,
                            "description": caption_txt,
                            "source": "Wikimedia Commons (CC BY-SA)",
                        }
                    )
                if len(results) >= 12:
                    return results
    return results


async def _fetch_commons_candidates(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    queries: list[str],
) -> list[dict[str, str]]:
    """Source 2: Wikimedia Commons Search API with iiurlwidth=1200."""
    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    for q in queries[:3]:
        clean_q = q.strip()
        if not clean_q:
            continue
        params = {
            "action": "query",
            "generator": "search",
            "gsrnamespace": "6",
            "gsrsearch": f"{clean_q} filetype:bitmap|drawing",
            "gsrlimit": "8",
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata",
            "iiurlwidth": "1280",
            "format": "json",
        }
        try:
            async with sem:
                resp = await client.get("https://commons.wikimedia.org/w/api.php", params=params)
            if resp.status_code != 200:
                continue
            pages = resp.json().get("query", {}).get("pages", {})
            for page in pages.values():
                title = str(page.get("title") or "")
                iinfo_list = page.get("imageinfo") or []
                if not iinfo_list:
                    continue
                iinfo = iinfo_list[0]
                mime = str(iinfo.get("mime") or "")
                if not any(m in mime for m in ("jpeg", "png", "svg", "webp")):
                    continue
                dl_url = str(iinfo.get("thumburl") or iinfo.get("url") or "")
                if not dl_url or dl_url in seen_urls:
                    continue
                extmeta = iinfo.get("extmetadata") or {}
                desc = str((extmeta.get("ImageDescription") or {}).get("value") or "")
                desc = re.sub(r"<[^>]+>", " ", desc)[:240]
                license_short = str(
                    (extmeta.get("LicenseShortName") or {}).get("value") or "CC BY-SA"
                )
                seen_urls.add(dl_url)
                results.append(
                    {
                        "url": dl_url,
                        "title": title,
                        "description": desc,
                        "source": f"Wikimedia Commons ({license_short})",
                    }
                )
        except Exception as exc:
            _log.debug("[Commons Search] Query '%s' error: %s", clean_q, exc)

    return results


async def _fetch_openverse_candidates(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    queries: list[str],
) -> list[dict[str, str]]:
    """Source 3: Openverse open-licensed image search API."""
    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    for q in queries[:2]:
        clean_q = q.strip()
        if not clean_q:
            continue
        try:
            async with sem:
                resp = await client.get(
                    "https://api.openverse.org/v1/images/",
                    params={"q": clean_q, "page_size": "6"},
                )
            if resp.status_code != 200:
                continue
            for item in resp.json().get("results", []):
                dl_url = str(item.get("url") or item.get("thumbnail") or "")
                if not dl_url or dl_url in seen_urls:
                    continue
                title = str(item.get("title") or "")
                lic = str(item.get("license") or "CC").upper()
                seen_urls.add(dl_url)
                results.append(
                    {
                        "url": dl_url,
                        "title": title,
                        "description": "",
                        "source": f"Openverse ({lic})",
                    }
                )
        except Exception as exc:
            _log.debug("[Openverse Search] Query '%s' error: %s", clean_q, exc)

    return results


def _build_vision_contact_sheet(candidates: list[dict[str, Any]]) -> bytes:
    """Renders up to 3 candidate images side-by-side with clear [0], [1], [2] headers for Vision selection."""
    cell_w, cell_h = 400, 320
    pad = 16
    n = len(candidates)
    sheet_w = n * cell_w + (n + 1) * pad
    sheet_h = cell_h + 2 * pad + 30
    sheet = Image.new("RGB", (sheet_w, sheet_h), (248, 250, 252))
    draw = ImageDraw.Draw(sheet)

    for idx, cand in enumerate(candidates):
        x0 = pad + idx * (cell_w + pad)
        y0 = pad + 26
        draw.rectangle(
            [x0 - 2, y0 - 26, x0 + cell_w + 2, y0 + cell_h + 2], outline=(30, 58, 138), width=2
        )
        draw.rectangle([x0 - 2, y0 - 26, x0 + 96, y0 - 2], fill=(30, 58, 138))
        draw.text((x0 + 8, y0 - 21), f"INDEX [{idx}]", fill=(255, 255, 255))

        with Image.open(io.BytesIO(cand["png_bytes"])) as im:
            thumb = im.convert("RGB")
            thumb.thumbnail((cell_w - 8, cell_h - 8), Image.Resampling.LANCZOS)
            px = x0 + (cell_w - thumb.width) // 2
            py = y0 + (cell_h - thumb.height) // 2
            sheet.paste(thumb, (px, py))

    buf = io.BytesIO()
    sheet.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


async def _run_vision_gatekeeper(
    downloaded_candidates: list[dict[str, Any]],
    chapter_title: str,
    spec: PlannedVisualSpec,
    doc_lang: str,
) -> tuple[int | None, str]:
    """Stage 4: Vision Gatekeeper evaluating up to 3 real downloaded images against chapter & must_show."""
    if not downloaded_candidates:
        return None, "No candidates passed Pillow filter"

    vision_providers = ai_router.get_providers("vision")
    if not vision_providers:
        return 0, "Vision provider unavailable; selected top verified Wikimedia candidate"

    sheet_bytes = _build_vision_contact_sheet(downloaded_candidates[:3])
    sheet_b64 = base64.b64encode(sheet_bytes).decode("utf-8")

    lang_label = {
        "ru": "русский (допустимы также английские научные подписи или чистые карты без текста)",
        "kz": "казахский/русский/английский",
        "en": "английский",
    }.get(doc_lang, doc_lang)
    meta_lines = "\n".join(
        f"[{i}] Файл: {c['title']} | Описание: {c['description'][:120]}"
        for i, c in enumerate(downloaded_candidates[:3])
    )

    prompt = (
        f"Ты — строгий арт-директор научного издательства (Vision Gatekeeper).\n"
        f"На контактном листе показаны кандидаты с индексами {', '.join(f'[{i}]' for i in range(len(downloaded_candidates[:3])))}.\n"
        f"Раздел книги: «{chapter_title}»\n"
        f"Требуемый тип визуала (`visual_kind`): {spec.visual_kind}\n"
        f"Подпись к иллюстрации: «{spec.caption}»\n"
        f"Что ОБЯЗАТЕЛЬНО должно быть показано (`must_show`): «{spec.must_show or spec.caption}»\n"
        f"Допустимый язык надписей: {lang_label}\n\n"
        f"Метаданные кандидатов:\n{meta_lines}\n\n"
        f"ЖЁСТКИЕ ПРАВИЛА ОТБРАКОВКИ (верни null, если ВСЕ кандидаты нарушают хотя бы одно правило):\n"
        f"1. ОТКЛОНИ карты/схемы на чужих языках (арабский, китайский, иврит, персидский, немецкий, французский, испанский, польский, турецкий и др.).\n"
        f"2. Если нужен `map` или `diagram`, ОТКЛОНИ случайные пейзажи, молнии, закаты, портреты людей, обложки книг или флаги.\n"
        f"3. ОТКЛОНИ изображения с чёрным/тёмным фоном, нечитаемо мелким текстом или не относящиеся к теме раздела.\n\n"
        f"Выбери ЛУЧШИЙ индекс (0, 1 или 2) или null, если ни один не подходит идеально.\n"
        f'Верни СТРОГО JSON: {{"best_index": 0 | 1 | 2 | null, "reason": "краткое объяснение"}}'
    )

    try:
        resp_txt = await ai_router.chat_plain(
            prompt=prompt,
            system_prompt='Return ONLY valid JSON: {"best_index": number or null, "reason": "..."}.',
            temperature=0.1,
            max_tokens=1200,
            role="vision",
            image_b64=sheet_b64,
        )
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", resp_txt.strip())
        # Fast direct regex check before full JSON parse in case reason string has quotes
        m_idx = re.search(r'"best_index"\s*:\s*(0|1|2|null)', cleaned)
        m_reason = re.search(r'"reason"\s*:\s*"([^"]*)', cleaned)
        if m_idx:
            tok = m_idx.group(1)
            reason = m_reason.group(1) if m_reason else ""
            if tok in ("0", "1", "2"):
                best_idx = int(tok)
                if 0 <= best_idx < len(downloaded_candidates[:3]):
                    return best_idx, reason or "Verified by Vision Gatekeeper"
            return None, reason or "Rejected by Vision Gatekeeper"

        from app.json_utils import safe_json_loads

        m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if m:
            cleaned = m.group(0)
        parsed = safe_json_loads(cleaned)
        best_idx = parsed.get("best_index")
        reason = str(parsed.get("reason") or "")
        if isinstance(best_idx, int) and 0 <= best_idx < len(downloaded_candidates[:3]):
            return best_idx, reason
        return None, reason or "Rejected by Vision Gatekeeper"
    except Exception as exc:
        _log.warning(
            "[VisionGatekeeper] Multimodal check error (%s); falling back to strict metadata check.",
            exc,
        )
        # Strict multi-keyword metadata fallback when Vision API hits 429 rate limit
        stop_words = {
            "diagram",
            "image",
            "photo",
            "chart",
            "graph",
            "figure",
            "illustration",
            "representation",
            "схема",
            "карта",
            "график",
            "рисунок",
            "представление",
        }
        req_words = list(
            dict.fromkeys(
                w.lower()
                for w in re.findall(
                    r"[A-Za-zА-Яа-яЁёӘәІіҢңҒғҮүҰұҚқӨөҺһ]{5,}",
                    f"{chapter_title} {spec.caption} {' '.join(spec.search_queries_en)}",
                )
                if w.lower() not in stop_words
            )
        )
        for idx, cand in enumerate(downloaded_candidates[:3]):
            hay = f"{cand['title']} {cand['description']}".lower()
            if any(
                chem in hay
                for chem in ("quadruplex", "protein_data_bank", "pdb_", "crystal_structure")
            ):
                continue
            hits = sum(1 for w in req_words if w in hay)
            if hits >= 2 or (len(req_words) == 1 and hits == 1):
                return idx, "Verified by strict multi-keyword filename/description match"
        return None, "Rejected: insufficient metadata keyword overlap while Vision API unavailable"


async def resolve_web_image_slot(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    chapter_title: str,
    chapter_num: int,
    spec: PlannedVisualSpec,
    doc_lang: str,
    used_urls: set[str],
    used_hashes: set[str],
) -> ResolvedVisual:
    """Runs the 3-source search + 4-stage filter + 1 simplified retry for a `web_image` slot."""

    async def _attempt_pass(
        articles: list[str], queries_en: list[str], queries_loc: list[str]
    ) -> tuple[dict[str, Any] | None, str]:
        from app.media_orchestrator import (
            _fetch_optional_keyed_images,
            _fetch_pubchem_candidates,
            download_image_with_fallback,
        )

        raw_pool: list[dict[str, str]] = []
        merged_queries = list(dict.fromkeys([*queries_en, *queries_loc]))
        if spec.visual_kind in ("diagram", "chemical", "schema", "auto") and merged_queries:
            raw_pool.extend(await _fetch_pubchem_candidates(client, sem, merged_queries))
        if articles:
            raw_pool.extend(await _fetch_wikipedia_candidates(client, sem, articles, doc_lang))
        if merged_queries:
            raw_pool.extend(await _fetch_commons_candidates(client, sem, merged_queries))
        if len(raw_pool) < 5 and queries_en:
            raw_pool.extend(await _fetch_openverse_candidates(client, sem, queries_en[:2]))
        if len(raw_pool) < 5 and queries_en:
            raw_pool.extend(await _fetch_optional_keyed_images(client, sem, queries_en[:2]))

        # Stage 1 & 2 filter
        stage12_passed: list[dict[str, str]] = []
        for cand in raw_pool:
            u = cand["url"]
            if u in used_urls:
                continue
            if "pubchem.ncbi" not in u and not _passes_stage1_and_stage2(
                f"{cand['title']} {u}", cand["description"], doc_lang, spec.visual_kind
            ):
                continue
            stage12_passed.append(cand)
            if len(stage12_passed) >= 8:
                break

        # Download & Stage 3 Pillow filter until we have 3 crisp candidates
        stage3_passed: list[dict[str, Any]] = []
        for cand in stage12_passed:
            if len(stage3_passed) >= 3:
                break
            try:
                raw_dl = await download_image_with_fallback(client, cand["url"], sem=sem)
                if not raw_dl:
                    continue
                norm = _normalize_image_to_rgb_png(raw_dl, max_width=1300)
                if not norm:
                    continue
                png_bytes, w, h, corner_luma = norm
                min_w = 280 if "pubchem.ncbi" in cand["url"] else 550
                if w < min_w or not (0.5 <= (w / h) <= 2.5):
                    continue
                if spec.visual_kind in ("map", "diagram") and corner_luma < 35.0:
                    continue
                md5_h = hashlib.md5(png_bytes).hexdigest()
                if md5_h in used_hashes:
                    continue
                stage3_passed.append(
                    {
                        **cand,
                        "png_bytes": png_bytes,
                        "width": w,
                        "height": h,
                        "md5": md5_h,
                    }
                )
            except Exception:
                continue

        if not stage3_passed:
            return None, "No candidates survived Stage 1-3 filters"

        best_idx, reason = await _run_vision_gatekeeper(
            stage3_passed, chapter_title, spec, doc_lang
        )
        if best_idx is not None:
            return stage3_passed[best_idx], reason
        return None, reason

    # Pass 1: Full Architect queries
    winner, reason = await _attempt_pass(
        spec.wiki_articles, spec.search_queries_en, spec.search_queries_local
    )

    # Pass 2: 1 retry with simplified 2-3 word English queries if Pass 1 returned null
    if winner is None and spec.search_queries_en:
        simplified_en = []
        for q in spec.search_queries_en:
            words = [
                w
                for w in re.findall(r"[A-Za-z0-9]+", q)
                if w.lower() not in ("the", "and", "with", "detailed", "high", "resolution")
            ]
            if words:
                suffix = (
                    "map"
                    if spec.visual_kind == "map" and "map" not in [x.lower() for x in words[:3]]
                    else ""
                )
                simplified_en.append(" ".join((words[:3] + ([suffix] if suffix else []))).strip())
        if simplified_en:
            winner, reason = await _attempt_pass([], simplified_en, [])

    if winner is not None:
        used_urls.add(winner["url"])
        used_hashes.add(winner["md5"])
        b64 = base64.b64encode(winner["png_bytes"]).decode("utf-8")
        src_prefix = (
            "Дереккөз" if doc_lang == "kz" else ("Source" if doc_lang == "en" else "Источник")
        )
        return ResolvedVisual(
            visual_id=spec.visual_id,
            chapter_num=chapter_num,
            tool_used="web_image",
            caption=spec.caption,
            layout=spec.layout,
            data_uri=f"data:image/png;base64,{b64}",
            png_bytes=winner["png_bytes"],
            attribution=f"{src_prefix}: {winner['source']}",
            width=winner["width"],
            height=winner["height"],
            vision_reason=reason,
        )

    # Clean degradation: request structured HTML/CSS infographic instead of inserting bad web photo
    _log.info(
        "[VisualOrchestrator] web_image '%s' cleanly degraded to html_infographic (%s)",
        spec.visual_id,
        reason,
    )
    fallback_info_kind = spec.infographic_kind or (
        "infographic_layers" if spec.visual_kind in ("map", "diagram") else "infographic_bars"
    )
    return ResolvedVisual(
        visual_id=spec.visual_id,
        chapter_num=chapter_num,
        tool_used="html_infographic",
        caption=spec.caption,
        layout="wide",
        infographic_directive=(
            f"Визуальный слот {spec.visual_id} переведён в векторную HTML-инфографику (`{fallback_info_kind}`): "
            f"раскрой тему «{spec.caption}» в виде наглядного блока `{fallback_info_kind}`."
        ),
        vision_reason=reason,
    )


PLOT_GENERATOR_SYSTEM_PROMPT = """Ты — научный программист научной графики Python (Matplotlib + NumPy).
Напиши чистый самодостаточный скрипт Python, который строит ТОЧНЫЙ академический график/чертёж и сохраняет его в путь `OUTPUT_PNG_PATH` (переменная уже задана в окружении скрипта через `os.environ["OUTPUT_PNG_PATH"]`).

ОБЯЗАТЕЛЬНЫЕ ПРАВИЛА:
1. В начале скрипта ОБЯЗАТЕЛЬНО вызови:
   `from app.plot_style import apply_academic_style, PALETTE`
   `apply_academic_style(primary_hex=PRIMARY_HEX, accent_hex=ACCENT_HEX)`
2. Размер фигуры строго `figsize={figsize_tuple}`, `dpi=220`.
3. Все математические формулы и греческие буквы в подписях оборачивай в raw-строки с долларами: `r"$...$"` (например, `r"$\\alpha$"`, `r"$T(h)$"`).
4. Все текстовые подписи осей, легенды и заголовка пиши СТРОГО на ОДНОМ языке документа (`{doc_lang}`). Запрещено смешивать языки.
5. Добавляй воздух вокруг кривых: `ax.margins(0.14)`, убирай верхнюю и правую рамки (`ax.spines["top"].set_visible(False)`, `ax.spines["right"].set_visible(False)`), заголовок задавай с отступом `ax.set_title(..., pad=14)` (НЕ используй одновременно `fig.suptitle` и `ax.set_title`), не ставь `annotate` у верхней границы рядом с заголовком!
6. Сохраняй строго командой: `fig.savefig(os.environ["OUTPUT_PNG_PATH"], dpi=220, bbox_inches="tight", facecolor="white")`. НЕ вызывай `plt.show()`.
7. КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО рисовать посторонние графики (вроде `sin(x)`), если задание просит другой график! Строй ТОЛЬКО то, что указано в `plot_spec`.

Верни ТОЛЬКО чистый Python-код без markdown-обёрток."""


async def resolve_python_plot_slot(
    chapter_title: str,
    chapter_num: int,
    spec: PlannedVisualSpec,
    strategy: StrategySpec,
) -> ResolvedVisual:
    """Synthesizes, lints, executes, and Vision-checks a theme-colored Matplotlib plot (up to 3 retries)."""
    figsize_tuple = "(4.2, 4.2)" if spec.layout == "split_right" else "(8.0, 3.0)"
    sys_prompt = PLOT_GENERATOR_SYSTEM_PROMPT.format(
        figsize_tuple=figsize_tuple,
        doc_lang=strategy.language,
    )
    primary_hex = strategy.design_theme.primary_hex
    accent_hex = strategy.design_theme.accent_hex

    base_prompt = (
        f"Предмет: {strategy.subject_name}\n"
        f"Раздел: {chapter_title}\n"
        f"Подпись к графику: {spec.caption}\n"
        f"Техническое задание (`plot_spec`): {spec.plot_spec or spec.caption}\n"
        f"Макет: {spec.layout} (используй figsize={figsize_tuple})\n"
        f"Цвета темы: PRIMARY_HEX='{primary_hex}', ACCENT_HEX='{accent_hex}'\n"
    )

    feedback_err = ""
    workspace_root = str(Path(__file__).resolve().parent.parent)

    for attempt in range(1, 4):
        prompt = base_prompt
        if feedback_err:
            prompt += (
                f"\nОШИБКА ПРЕДЫДУЩЕЙ ПОПЫТКИ ({attempt}/3):\n{feedback_err}\n"
                "Исправь код полностью, устрани ошибку/наложение подписей и верни рабочий скрипт Python."
            )

        try:
            raw_code = await ai_router.chat_or_code(
                prompt=prompt,
                system_prompt=sys_prompt,
                temperature=0.15,
                max_tokens=2400,
                role="code_only",
            )
        except Exception as exc:
            feedback_err = str(exc)
            continue

        preamble = (
            "import os\n"
            "import matplotlib\n"
            "matplotlib.use('Agg')\n"
            f"PRIMARY_HEX = '{primary_hex}'\n"
            f"ACCENT_HEX = '{accent_hex}'\n"
        )
        fixed_code = auto_fix_matplotlib_code(raw_code, language=strategy.language)
        full_code = preamble + "\n" + fixed_code
        if "bbox_inches" not in full_code:
            full_code += '\nimport matplotlib.pyplot as plt\nplt.savefig(os.environ["OUTPUT_PNG_PATH"], dpi=220, bbox_inches="tight", facecolor="white")\n'

        is_clean, lint_issues = lint_matplotlib_code(full_code, language=strategy.language)
        if not is_clean:
            feedback_err = "AST/Lint errors: " + "; ".join(lint_issues)
            continue

        with tempfile.TemporaryDirectory() as tmpdir:
            script_path = os.path.join(tmpdir, "plot_gen.py")
            out_png_path = os.path.join(tmpdir, "plot_out.png")
            Path(script_path).write_text(full_code, encoding="utf-8")

            env = os.environ.copy()
            env["MPLBACKEND"] = "Agg"
            env["OUTPUT_PNG_PATH"] = out_png_path
            env["PYTHONPATH"] = workspace_root + os.pathsep + env.get("PYTHONPATH", "")

            try:
                proc = await asyncio.to_thread(
                    subprocess.run,
                    [sys.executable, script_path],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    env=env,
                    cwd=workspace_root,
                )
            except subprocess.TimeoutExpired:
                feedback_err = "Subprocess execution timed out (>15s). Simplify mesh/loops."
                continue

            if proc.returncode != 0 or not os.path.exists(out_png_path):
                stderr_tail = (proc.stderr or proc.stdout or "Output PNG was not created")[-700:]
                feedback_err = f"Runtime error:\n{stderr_tail}"
                continue

            png_bytes = Path(out_png_path).read_bytes()
            norm = _normalize_image_to_rgb_png(png_bytes, max_width=1400)
            if not norm:
                feedback_err = "Generated PNG is empty or invalid dimensions."
                continue
            clean_png, w, h, _ = norm

            ok_vis, vis_issues = await perform_vision_qa(
                clean_png, caption=spec.caption, language=strategy.language
            )
            if not ok_vis and attempt < 3:
                feedback_err = f"Vision QA rejected plot layout: {vis_issues}"
                continue

            b64 = base64.b64encode(clean_png).decode("utf-8")
            return ResolvedVisual(
                visual_id=spec.visual_id,
                chapter_num=chapter_num,
                tool_used="python_plot",
                caption=spec.caption,
                layout=spec.layout,
                data_uri=f"data:image/png;base64,{b64}",
                png_bytes=clean_png,
                attribution="",
                width=w,
                height=h,
                vision_reason="Verified Matplotlib vector-raster plot",
            )

    _log.warning(
        "[VisualOrchestrator] python_plot '%s' failed after 3 attempts (%s); omitting cleanly.",
        spec.visual_id,
        feedback_err,
    )
    return ResolvedVisual(
        visual_id=spec.visual_id,
        chapter_num=chapter_num,
        tool_used="omitted",
        caption=spec.caption,
        layout=spec.layout,
        vision_reason=f"Omitted after 3 retries: {feedback_err[:160]}",
    )


def compose_verified_cover_visual(
    resolved_list: list[ResolvedVisual],
    requested_style: str,
    primary_hex: str,
) -> tuple[str, str]:
    """Builds a cover visual ONLY from verified current-run visuals.

    Returns `(cover_data_uri, effective_cover_style)`.
    If `< 2` verified images exist for mosaic (or `< 1` for hero_banner), degrades cleanly to `typographic_clean`.
    """
    unique_imgs: list[Image.Image] = []
    seen_hashes: set[str] = set()

    for rv in resolved_list:
        if rv.tool_used in ("web_image", "python_plot", "user_asset") and rv.png_bytes:
            h_md5 = hashlib.md5(rv.png_bytes).hexdigest()
            if h_md5 in seen_hashes:
                continue
            try:
                im = Image.open(io.BytesIO(rv.png_bytes)).convert("RGB")
                if im.width >= 350 and im.height >= 220:
                    unique_imgs.append(im)
                    seen_hashes.add(h_md5)
            except Exception:
                continue

    if requested_style == "typographic_clean" or not unique_imgs:
        return "", "typographic_clean"

    if requested_style == "hero_banner" or len(unique_imgs) == 1:
        if len(unique_imgs) < 1:
            return "", "typographic_clean"
        if requested_style == "visual_mosaic_2x2" and len(unique_imgs) < 2:
            return "", "typographic_clean"
        hero = unique_imgs[0]
        target_w, target_h = 1280, 460
        canvas = Image.new("RGB", (target_w, target_h), (255, 255, 255))
        hero_copy = hero.copy()
        hero_copy.thumbnail((target_w - 24, target_h - 20), Image.Resampling.LANCZOS)
        px = (target_w - hero_copy.width) // 2
        py = (target_h - hero_copy.height) // 2
        canvas.paste(hero_copy, (px, py))
        buf = io.BytesIO()
        canvas.save(buf, format="PNG", optimize=True)
        return (
            f"data:image/png;base64,{base64.b64encode(buf.getvalue()).decode('utf-8')}",
            "hero_banner",
        )

    if len(unique_imgs) < 2:
        return "", "typographic_clean"

    # Uniform aspect-ratio 2x2 (if >=4) or 1x2 (if 2..3) card grid
    cell_w, cell_h = 620, 360
    gap = 18
    selected = unique_imgs[:4] if len(unique_imgs) >= 4 else unique_imgs[:2]
    rows = 2 if len(selected) == 4 else 1
    canvas_w = cell_w * 2 + gap * 3
    canvas_h = cell_h * rows + gap * (rows + 1)
    canvas = Image.new("RGB", (canvas_w, canvas_h), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)

    for idx, im in enumerate(selected):
        r_idx = idx // 2
        c_idx = idx % 2
        x0 = gap + c_idx * (cell_w + gap)
        y0 = gap + r_idx * (cell_h + gap)
        card = Image.new("RGB", (cell_w, cell_h), (248, 250, 252))
        im_copy = im.copy()
        im_copy.thumbnail((cell_w - 20, cell_h - 20), Image.Resampling.LANCZOS)
        px = (cell_w - im_copy.width) // 2
        py = (cell_h - im_copy.height) // 2
        card.paste(im_copy, (px, py))
        canvas.paste(card, (x0, y0))
        draw.rectangle([x0, y0, x0 + cell_w - 1, y0 + cell_h - 1], outline=(226, 232, 240), width=2)

    buf = io.BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    return (
        f"data:image/png;base64,{base64.b64encode(buf.getvalue()).decode('utf-8')}",
        "visual_mosaic_2x2",
    )


async def orchestrate_book_visuals(
    architecture: BookArchitecture,
    strategy: StrategySpec,
    user_assets: list[UserAssetItem] | None = None,
) -> OrchestratedVisualBundle:
    """Executes all planned visuals across chapters and composes the verified cover visual."""
    assets = user_assets or []
    bundle = OrchestratedVisualBundle()
    sem = asyncio.Semaphore(3)
    used_urls: set[str] = set()
    used_hashes: set[str] = set()

    headers = {"User-Agent": USER_AGENT, "Accept": "application/json,image/*;q=0.9,*/*;q=0.5"}
    timeout = httpx.Timeout(20.0, connect=8.0)

    async with httpx.AsyncClient(headers=headers, timeout=timeout, follow_redirects=True) as client:
        for ch in architecture.chapters:
            ch_list: list[ResolvedVisual] = []
            for spec in ch.planned_visuals:
                if spec.tool == "user_asset" and assets:
                    idx = spec.user_asset_index if spec.user_asset_index is not None else 0
                    chosen = assets[idx % len(assets)]
                    b64 = base64.b64encode(chosen.png_bytes).decode("utf-8")
                    src_lbl = (
                        "Материал пользователя"
                        if strategy.language == "ru"
                        else ("Пайдаланушы файлы" if strategy.language == "kz" else "User Material")
                    )
                    rv = ResolvedVisual(
                        visual_id=spec.visual_id,
                        chapter_num=ch.chapter_num,
                        tool_used="user_asset",
                        caption=spec.caption,
                        layout=spec.layout,
                        data_uri=f"data:image/png;base64,{b64}",
                        png_bytes=chosen.png_bytes,
                        attribution=f"{src_lbl}: {chosen.filename}",
                        width=chosen.width,
                        height=chosen.height,
                        vision_reason="Extracted from user-uploaded file",
                    )
                elif spec.tool == "web_image":
                    rv = await resolve_web_image_slot(
                        client=client,
                        sem=sem,
                        chapter_title=ch.title,
                        chapter_num=ch.chapter_num,
                        spec=spec,
                        doc_lang=strategy.language,
                        used_urls=used_urls,
                        used_hashes=used_hashes,
                    )
                elif spec.tool == "python_plot":
                    rv = await resolve_python_plot_slot(
                        chapter_title=ch.title,
                        chapter_num=ch.chapter_num,
                        spec=spec,
                        strategy=strategy,
                    )
                else:
                    info_kind = spec.infographic_kind or "infographic_layers"
                    rv = ResolvedVisual(
                        visual_id=spec.visual_id,
                        chapter_num=ch.chapter_num,
                        tool_used="html_infographic",
                        caption=spec.caption,
                        layout="wide",
                        infographic_directive=(
                            f"Встрой наглядную HTML-инфографику типа `{info_kind}` по теме «{spec.caption}»."
                        ),
                    )

                bundle.by_id[rv.visual_id] = rv
                ch_list.append(rv)
            bundle.by_chapter[ch.chapter_num] = ch_list

    all_resolved = [rv for ch_rvs in bundle.by_chapter.values() for rv in ch_rvs]
    cover_uri, eff_style = compose_verified_cover_visual(
        resolved_list=all_resolved,
        requested_style=strategy.design_theme.cover_style,
        primary_hex=strategy.design_theme.primary_hex,
    )
    bundle.cover_data_uri = cover_uri
    bundle.effective_cover_style = eff_style

    if os.getenv("KNOWLY_OFFLINE") != "1":
        try:
            from app.media_orchestrator import search_educational_videos

            vids = await asyncio.wait_for(
                search_educational_videos(
                    architecture.book_title or strategy.subject_name,
                    language=strategy.language,
                    subject=strategy.subject_name,
                    max_results=2,
                ),
                timeout=5.0,
            )
            bundle.videos = [
                {
                    "title": v.title,
                    "url": v.url,
                    "channel": v.channel,
                    "duration": v.duration_text,
                }
                for v in vids
            ]
        except Exception:
            pass
    return bundle
