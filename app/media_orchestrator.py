"""app/media_orchestrator.py — Unified Media & Asset Orchestrator (Stage 2).

Single source of truth across Handbooks, 16:9 Presentations, Documents, Research, and Chat for:
1. Verified web & scientific images:
   - PubChem PUG REST (2D molecular / chemical diagrams on crisp white background)
   - Wikipedia REST Media API (with compliant Wikimedia 1280px/960px thumbnail widths)
   - Wikimedia Commons Search API (iiurlwidth=1280 + extmetadata licenses)
   - Openverse CC API, Europe PMC, and keyed providers (Tavily / Brave / Google CSE / Unsplash / Pexels)
   - 4-stage filtering (foreign suffix, visual_kind semantic guard, Pillow RGB + corner luma, Vision QA)
2. Educational videos:
   - YouTube Data API v3 / Brave Video Search / Keyless YouTube ytInitialData JSON search
   - Shorts/music/irrelevant duration filtering + relevance scoring
   - Caption/transcript & oEmbed extraction for turning lecture videos into notes
3. Factual & academic web search:
   - Wikipedia (RU/KK/EN extracts), OpenAlex (abstract reconstruction + DOI), arXiv API,
     DuckDuckGo Instant Answer, and keyed Brave/Tavily/Google CSE
4. Persistent disk + SQLite `media_asset_cache` to prevent duplicate downloads and Vision quota waste.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import io
import json
import logging
import os
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageDraw, ImageStat

from app.ai_router import ai_router
from app.ssrf_guard import async_validate_public_http_url

_log = logging.getLogger("knowly.media_orchestrator")

USER_AGENT = "KnowlyAcademicAgent/2.0 (https://knowly.ai; academic-research)"

# Valid Wikimedia standard thumbnail buckets per https://w.wiki/GHai
WIKIMEDIA_VALID_WIDTH = "1280"
WIKIMEDIA_FALLBACK_WIDTH = "960"

DEFAULT_CACHE_TTL_IMAGES = 7 * 86400.0
DEFAULT_CACHE_TTL_SEARCH = 24 * 3600.0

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
    "et",
    "lt",
    "lv",
    "sk",
    "sl",
    "gl",
    "be",
    "mk",
    "sq",
    "hy",
    "ka",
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
    "watermark",
    "shutterstock",
    "dreamstime",
    "istockphoto",
    "depositphotos",
    "123rf",
    "alamy",
    "gettyimages",
    "vectorstock",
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

# Common Russian/Kazakh <-> English domain terms to boost recall across scientific repositories
RU_TO_EN_DOMAIN_TERMS: dict[str, str] = {
    "фотосинтез": "Photosynthesis chloroplast diagram",
    "хлоропласт": "Chloroplast structure diagram",
    "митохондр": "Mitochondrion structure diagram",
    "клетк": "Biological cell structure diagram",
    "днк": "DNA double helix chemical structure",
    "рнк": "RNA structure diagram",
    "атмосфер": "Earth atmosphere layers diagram",
    "тропосфер": "Troposphere atmosphere profile",
    "стратосфер": "Stratosphere ozone layer atmosphere diagram",
    "климат": "Climate zone world map",
    "казахстан": "Kazakhstan physical map geography",
    "холодная войн": "Cold War Europe map alliances",
    "холодной войн": "Cold War Europe map alliances",
    "тригонометр": "Unit circle trigonometry",
    "закон ома": "Ohm law electric circuit diagram",
    "закон кулон": "Coulomb law electric field diagram",
    "закон ньютон": "Newton laws mechanics force diagram",
    "электродинамик": "Electrodynamics magnetic electric field diagram",
    "электрическ": "Electric field charge lines diagram",
    "термодинамик": "Thermodynamics Carnot cycle diagram",
    "сердц": "Human heart anatomy diagram",
    "нейрон": "Neuron anatomy synapse diagram",
    "вулкан": "Volcano cross section diagram",
    "тектоник": "Plate tectonics diagram",
    "солнечн": "Solar system planets diagram",
    "глюкоз": "Glucose molecule structure",
    "бензол": "Benzene ring structure",
    "атом": "Atomic orbital structure diagram",
}

RU_TO_EN_SCHOLARLY_TERMS: dict[str, tuple[str, tuple[str, ...]]] = {
    "фотосинтез": (
        "photosynthesis light reactions Calvin cycle",
        ("photosynth", "chloroplast", "chlorophyll", "calvin"),
    ),
    "хлоропласт": (
        "chloroplast photosynthesis thylakoid",
        ("chloroplast", "thylakoid", "photosynth"),
    ),
    "митохондр": (
        "mitochondria ATP cellular respiration",
        ("mitochondri", "respiration", "oxidative"),
    ),
    "закон ома": (
        "Ohm's law electrical resistance current voltage",
        ("ohm", "resistan", "voltage", "conduct"),
    ),
    "закон кулон": (
        "Coulomb's law electrostatics electric force",
        ("coulomb", "electrostat", "charge"),
    ),
    "закон ньютон": (
        "Newton's laws of motion classical mechanics",
        ("newton", "momentum", "acceleration", "mechanics"),
    ),
    "электродинамик": (
        "classical electrodynamics Maxwell equations",
        ("electrodynam", "maxwell", "electromagnet", "ohm"),
    ),
    "термодинамик": (
        "laws of thermodynamics entropy Carnot cycle",
        ("thermodynam", "entropy", "carnot"),
    ),
    "атмосфер": (
        "Earth atmosphere vertical structure troposphere stratosphere",
        ("atmosphere", "troposphere", "stratosphere", "ozone"),
    ),
    "климат": (
        "climate classification Köppen atmospheric circulation",
        ("climate", "koppen", "precipitation", "circulation"),
    ),
    "тригонометр": (
        "trigonometry trigonometric functions unit circle",
        ("trigonometr", "sine", "cosine", "radian"),
    ),
    "холодная войн": (
        "Cold War geopolitics NATO Warsaw Pact history",
        ("cold war", "soviet", "nato", "warsaw"),
    ),
    "холодной войн": (
        "Cold War geopolitics NATO Warsaw Pact history",
        ("cold war", "soviet", "nato", "warsaw"),
    ),
    "днк": (
        "DNA double helix replication molecular genetics",
        ("dna", "nucleotide", "helix", "replication"),
    ),
    "глюкоз": (
        "glucose glycolysis carbohydrate biochemistry",
        ("glucose", "glycolysis", "hexose", "monosaccharide"),
    ),
}

PUBCHEM_COMPOUND_MAP: dict[str, str] = {
    "глюкоз": "glucose",
    "glucose": "glucose",
    "фруктоз": "fructose",
    "сахароз": "sucrose",
    "sucrose": "sucrose",
    "атф": "adenosine triphosphate",
    "atp": "adenosine triphosphate",
    "адф": "adenosine diphosphate",
    "бензол": "benzene",
    "benzene": "benzene",
    "этанол": "ethanol",
    "ethanol": "ethanol",
    "метанол": "methanol",
    "метан": "methane",
    "methane": "methane",
    "этан": "ethane",
    "пропан": "propane",
    "ацетилен": "acetylene",
    "этилен": "ethylene",
    "аммиак": "ammonia",
    "ammonia": "ammonia",
    "аспирин": "aspirin",
    "aspirin": "aspirin",
    "кофеин": "caffeine",
    "caffeine": "caffeine",
    "мочевин": "urea",
    "глицин": "glycine",
    "аланин": "alanine",
    "уксусн": "acetic acid",
    "серн": "sulfuric acid",
    "азотн": "nitric acid",
    "хлороводород": "hydrochloric acid",
    "солян": "hydrochloric acid",
    "фенол": "phenol",
    "толуол": "toluene",
    "нафталин": "naphthalene",
    "вода": "water",
    "h2o": "water",
    "углекисл": "carbon dioxide",
    "co2": "carbon dioxide",
    "кислород": "oxygen",
    "перекис": "hydrogen peroxide",
    "хлорофилл": "chlorophyll a",
    "гемоглобин": "heme",
    "дофамин": "dopamine",
    "адреналин": "epinephrine",
    "витамин c": "ascorbic acid",
    "аскорбин": "ascorbic acid",
}

_MEM_CACHE: dict[str, tuple[float, Any]] = {}


@dataclass
class MediaImageAsset:
    url: str
    source_url: str
    title: str
    description: str
    source_name: str
    attribution: str
    png_bytes: bytes = b""
    width: int = 0
    height: int = 0
    md5: str = ""
    vision_verified: bool = False
    vision_reason: str = ""
    cached: bool = False


@dataclass
class MediaVideoAsset:
    video_id: str
    title: str
    url: str
    channel: str
    duration_text: str = ""
    duration_sec: int = 0
    views_text: str = ""
    thumbnail_url: str = ""
    source: str = "YouTube"
    language: str = "ru"
    captions_preview: str = ""


@dataclass
class MediaWebSource:
    title: str
    url: str
    domain: str
    snippet: str
    source_type: str = "encyclopedia"
    published_year: str = ""
    reliability_score: float = 0.92


@dataclass
class MediaBundle:
    topic: str
    language: str = "ru"
    images: list[MediaImageAsset] = field(default_factory=list)
    videos: list[MediaVideoAsset] = field(default_factory=list)
    web_sources: list[MediaWebSource] = field(default_factory=list)


def _media_cache_dir() -> Path:
    custom = os.getenv("KNOWLY_MEDIA_CACHE_DIR")
    base = Path(custom) if custom else Path("work") / "media_cache"
    base.mkdir(parents=True, exist_ok=True)
    return base


def clear_media_cache() -> None:
    """Clears in-memory cache dictionary (useful in test isolation)."""
    _MEM_CACHE.clear()


def _make_cache_key(media_type: str, query: str, extra: str = "") -> str:
    norm = re.sub(r"\s+", " ", f"v2|{media_type}|{query}|{extra}".lower()).strip()
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:24]


def _ensure_media_cache_table(conn: Any) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS media_asset_cache(
          cache_key TEXT PRIMARY KEY,
          media_type TEXT NOT NULL,
          query TEXT NOT NULL,
          source_name TEXT NOT NULL,
          source_url TEXT NOT NULL,
          attribution TEXT NOT NULL,
          metadata_json TEXT NOT NULL,
          local_path TEXT NOT NULL DEFAULT '',
          content_hash TEXT NOT NULL DEFAULT '',
          created_at DOUBLE PRECISION NOT NULL
        )
        """
    )


def _cache_get(cache_key: str, ttl_sec: float) -> Any | None:
    now = time.time()
    mem_hit = _MEM_CACHE.get(cache_key)
    if mem_hit is not None:
        ts, val = mem_hit
        if (now - ts) <= ttl_sec:
            if isinstance(val, list):
                return [
                    replace(item, cached=True) if isinstance(item, MediaImageAsset) else item
                    for item in val
                ]
            return val
        _MEM_CACHE.pop(cache_key, None)

    try:
        from app.db import db

        with db(read_only=True) as c:
            row = c.execute(
                "SELECT media_type, source_name, source_url, attribution, metadata_json, local_path, content_hash, created_at "
                "FROM media_asset_cache WHERE cache_key=?",
                (cache_key,),
            ).fetchone()
            if not row or (now - float(row["created_at"])) > ttl_sec:
                return None
            payload = json.loads(row["metadata_json"])
            mtype = str(row["media_type"])
            if mtype == "image" and isinstance(payload, list):
                assets: list[MediaImageAsset] = []
                for item in payload:
                    lpath = str(item.get("local_path") or "")
                    if lpath and os.path.exists(lpath):
                        raw_png = Path(lpath).read_bytes()
                        if len(raw_png) > 1000:
                            assets.append(
                                MediaImageAsset(
                                    url=item.get("url", ""),
                                    source_url=item.get("source_url", ""),
                                    title=item.get("title", ""),
                                    description=item.get("description", ""),
                                    source_name=item.get("source_name", ""),
                                    attribution=item.get("attribution", ""),
                                    png_bytes=raw_png,
                                    width=int(item.get("width", 0)),
                                    height=int(item.get("height", 0)),
                                    md5=item.get("md5", ""),
                                    vision_verified=bool(item.get("vision_verified")),
                                    vision_reason=item.get("vision_reason", ""),
                                    cached=True,
                                )
                            )
                if assets:
                    _MEM_CACHE[cache_key] = (now, assets)
                    return assets
            elif mtype == "video" and isinstance(payload, list):
                videos = [MediaVideoAsset(**item) for item in payload if isinstance(item, dict)]
                if videos:
                    _MEM_CACHE[cache_key] = (now, videos)
                    return videos
            elif mtype == "web" and isinstance(payload, list):
                webs = [MediaWebSource(**item) for item in payload if isinstance(item, dict)]
                if webs:
                    _MEM_CACHE[cache_key] = (now, webs)
                    return webs
    except Exception:
        pass
    return None


def _cache_put(cache_key: str, media_type: str, query: str, items: list[Any]) -> None:
    if not items:
        return
    now = time.time()
    _MEM_CACHE[cache_key] = (now, items)
    try:
        from app.db import db

        cdir = _media_cache_dir()
        serialized: list[dict[str, Any]] = []
        first_src = ""
        first_url = ""
        first_attr = ""
        first_path = ""
        first_hash = ""

        if media_type == "image":
            for img in items:
                if not isinstance(img, MediaImageAsset) or not img.png_bytes:
                    continue
                md5_h = img.md5 or hashlib.md5(img.png_bytes).hexdigest()
                fpath = cdir / f"{md5_h}.png"
                if not fpath.exists():
                    fpath.write_bytes(img.png_bytes)
                if not first_src:
                    first_src = img.source_name
                    first_url = img.source_url or img.url
                    first_attr = img.attribution
                    first_path = str(fpath)
                    first_hash = md5_h
                serialized.append(
                    {
                        "url": img.url,
                        "source_url": img.source_url,
                        "title": img.title,
                        "description": img.description,
                        "source_name": img.source_name,
                        "attribution": img.attribution,
                        "width": img.width,
                        "height": img.height,
                        "md5": md5_h,
                        "local_path": str(fpath),
                        "vision_verified": img.vision_verified,
                        "vision_reason": img.vision_reason,
                    }
                )
        elif media_type == "video":
            serialized = [asdict(v) for v in items if isinstance(v, MediaVideoAsset)]
            if serialized:
                first_src = serialized[0].get("source", "YouTube")
                first_url = serialized[0].get("url", "")
                first_attr = serialized[0].get("title", "")
        elif media_type == "web":
            serialized = [asdict(w) for w in items if isinstance(w, MediaWebSource)]
            if serialized:
                first_src = serialized[0].get("domain", "")
                first_url = serialized[0].get("url", "")
                first_attr = serialized[0].get("title", "")

        if not serialized:
            return

        with db(write=True) as c:
            _ensure_media_cache_table(c)
            c.execute(
                "INSERT INTO media_asset_cache (cache_key, media_type, query, source_name, source_url, attribution, metadata_json, local_path, content_hash, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(cache_key) DO UPDATE SET metadata_json=excluded.metadata_json, local_path=excluded.local_path, content_hash=excluded.content_hash, created_at=excluded.created_at",
                (
                    cache_key,
                    media_type,
                    query[:240],
                    first_src[:120],
                    first_url[:400],
                    first_attr[:300],
                    json.dumps(serialized, ensure_ascii=False),
                    first_path[:400],
                    first_hash[:64],
                    now,
                ),
            )
    except Exception:
        pass


def normalize_wikimedia_thumb_url(url: str, width: int = 1280) -> str:
    """Normalizes Wikimedia thumbnail width to an allowed bucket (e.g. 1280px instead of forbidden 1200px)."""
    if not url:
        return ""
    if "wikimedia.org" not in url and "wikipedia.org" not in url:
        return url
    valid_w = 1280 if width >= 1000 else 960
    # Upgrade small (<= 999px) or non-standard 1200px thumbs to valid 1280px bucket
    fixed = re.sub(r"/(\d{2,4})px-", f"/{valid_w}px-", url)
    fixed = re.sub(r"([?&]width=)(\d+)", rf"\g<1>{valid_w}", fixed)
    return fixed


def normalize_image_to_rgb_png(
    raw_bytes: bytes, max_width: int = 1350
) -> tuple[bytes, int, int, float] | None:
    """Validates raw image bytes with Pillow, composites transparency onto white, returns (png_bytes, w, h, corner_luma)."""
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


def passes_media_stage12_filter(
    title_or_url: str,
    description: str,
    doc_lang: str,
    visual_kind: str = "diagram",
) -> bool:
    """Applies Stage 1 (foreign language suffix & junk filter) and Stage 2 (visual_kind semantic guard)."""
    combined = f"{title_or_url} {description}".lower()
    fname_part = urllib.parse.unquote(title_or_url).lower()

    if NON_TARGET_SCRIPTS_RE.search(fname_part) or NON_TARGET_SCRIPTS_RE.search(description):
        return False

    if any(tok in fname_part for tok in JUNK_FILENAME_TOKENS):
        return False

    if re.search(
        r"\.(ogg|oga|ogv|webm|mp3|wav|flac|pdf|djvu|tif|tiff|xcf|stl|gif)(\?|$)", fname_part
    ):
        return False

    allowed_locales = {"en", doc_lang}
    if doc_lang == "kz":
        allowed_locales.update(("kk", "ru"))
    for m in re.finditer(
        r"(?:[-_(\s])([a-z]{2})(?:[-_.)\s]|\.(?:svg|png|jpg|jpeg|webp))", fname_part
    ):
        code = m.group(1)
        if code in FOREIGN_LOCALE_CODES and code not in allowed_locales:
            return False

    if visual_kind in ("map", "diagram"):
        if any(bad in combined for bad in MAP_DIAGRAM_FORBIDDEN_TOKENS):
            return False

    return True


def expand_bilingual_image_queries(
    queries: list[str], language: str = "ru", visual_kind: str = "diagram"
) -> list[str]:
    """Expands RU/KZ queries with English scientific counterparts while deduplicating cleanly."""
    expanded: list[str] = []

    def _add(q: str) -> None:
        clean_q = re.sub(r"\s+", " ", q).strip(" :.,;?!\"'")
        if clean_q and clean_q not in expanded:
            expanded.append(clean_q)

    for raw in queries:
        if not raw or not str(raw).strip():
            continue
        clean = str(raw).strip()
        low = clean.lower()
        for prefix, en_phrase in RU_TO_EN_DOMAIN_TERMS.items():
            if prefix in low:
                _add(en_phrase)
        _add(clean)
        # Stripped oblique case words for cleaner search
        stripped = re.sub(
            r"^(?:найди|покажи|скинь|отправь|скачай|сделай|нарисуй)\s+(?:фото|картинку|изображение|схему|рисунок)?\s*(?:по|про|о|на\s+тему)?\s*",
            "",
            clean,
            flags=re.IGNORECASE,
        ).strip()
        if stripped and stripped != clean:
            _add(stripped)

    return expanded[:6]


async def download_image_with_fallback(
    client: httpx.AsyncClient,
    url: str,
    sem: asyncio.Semaphore | None = None,
) -> bytes | None:
    """Downloads image bytes safely with automatic Wikimedia 1280px -> 960px thumbnail retry."""
    try:
        safe = await async_validate_public_http_url(url, max_length=1000)
    except ValueError:
        return None
    if not safe.startswith("https://"):
        return None

    candidates = [normalize_wikimedia_thumb_url(safe, width=1280)]
    if "thumb.wikimedia.org" in candidates[0] or "width=1280" in candidates[0]:
        alt_960 = normalize_wikimedia_thumb_url(safe, width=960)
        if alt_960 not in candidates:
            candidates.append(alt_960)
        # Also try unscaled Special:Redirect if thumb path returns 400
        m_fname = re.search(r"/thumb/[^/]+/[^/]+/([^/]+)/\d+px-", candidates[0])
        if m_fname:
            fname = urllib.parse.unquote(m_fname.group(1))
            candidates.append(
                f"https://commons.wikimedia.org/w/index.php?title=Special:Redirect/file/{urllib.parse.quote(fname)}&width=1280"
            )

    for target_url in candidates:
        try:
            if sem:
                async with sem:
                    resp = await client.get(target_url, follow_redirects=True)
            else:
                resp = await client.get(target_url, follow_redirects=True)
            if resp.status_code == 200 and len(resp.content) > 1500:
                return resp.content
        except Exception:
            continue
    return None


async def _fetch_pubchem_candidates(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    queries: list[str],
) -> list[dict[str, str]]:
    """Source 0: PubChem PUG REST API for verified crisp 2D chemical structures."""
    matched_compounds: list[str] = []
    combined = " ".join(queries).lower()
    for token, en_name in PUBCHEM_COMPOUND_MAP.items():
        if re.search(rf"(?:^|\W){re.escape(token)}", combined):
            if en_name not in matched_compounds:
                matched_compounds.append(en_name)
    if not matched_compounds:
        return []

    out: list[dict[str, str]] = []
    for cmp_name in matched_compounds[:2]:
        enc = urllib.parse.quote(cmp_name, safe="")
        img_url = (
            f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/{enc}/PNG?image_size=large"
        )
        page_url = f"https://pubchem.ncbi.nlm.nih.gov/#query={enc}"
        out.append(
            {
                "url": img_url,
                "source_url": page_url,
                "title": f"{cmp_name.title()} 2D Chemical Structure",
                "description": f"Verified chemical structural formula for {cmp_name} (PubChem NIH)",
                "source": "PubChem (NIH)",
            }
        )
    return out


async def _fetch_wikipedia_candidates(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    articles: list[str],
    doc_lang: str,
) -> list[dict[str, str]]:
    """Source 1: Wikipedia REST Page Media List API in doc_lang ('ru'/'kk') and 'en' (concurrently)."""
    wiki_langs = (
        ["kk", "ru", "en"]
        if doc_lang == "kz"
        else ([doc_lang, "en"] if doc_lang != "en" else ["en"])
    )

    async def _probe_one(clean_title: str, wlang: str) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        encoded = urllib.parse.quote(clean_title.replace(" ", "_"), safe="")
        media_url = f"https://{wlang}.wikipedia.org/api/rest_v1/page/media-list/{encoded}"
        article_page = f"https://{wlang}.wikipedia.org/wiki/{encoded}"
        try:
            async with sem:
                resp = await client.get(media_url)
                if resp.status_code == 404:
                    s_resp = await client.get(
                        f"https://{wlang}.wikipedia.org/w/api.php",
                        params={
                            "action": "opensearch",
                            "search": clean_title,
                            "limit": "1",
                            "namespace": "0",
                            "format": "json",
                        },
                    )
                    if s_resp.status_code == 200:
                        sdata = s_resp.json()
                        if isinstance(sdata, list) and len(sdata) >= 2 and sdata[1]:
                            enc2 = urllib.parse.quote(sdata[1][0].replace(" ", "_"), safe="")
                            article_page = f"https://{wlang}.wikipedia.org/wiki/{enc2}"
                            resp = await client.get(
                                f"https://{wlang}.wikipedia.org/api/rest_v1/page/media-list/{enc2}"
                            )
                if resp.status_code != 200:
                    return out
                payload = resp.json()
        except Exception:
            return out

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
                raw_src = str(srcset[-1].get("src") or "")
                if raw_src.startswith("//"):
                    best_src = "https:" + raw_src
                elif raw_src.startswith("http"):
                    best_src = raw_src

            if not best_src and item_title:
                clean_file = item_title.split(":", 1)[-1]
                best_src = (
                    f"https://commons.wikimedia.org/w/index.php?title=Special:Redirect/file/"
                    f"{urllib.parse.quote(clean_file)}&width={WIKIMEDIA_VALID_WIDTH}"
                )

            best_src = normalize_wikimedia_thumb_url(best_src, width=1280)
            if best_src:
                out.append(
                    {
                        "url": best_src,
                        "source_url": article_page,
                        "title": item_title,
                        "description": caption_txt,
                        "source": "Wikimedia Commons (CC BY-SA)",
                    }
                )
        return out

    tasks: list[Any] = []
    for raw_title in articles[:3]:
        clean_title = raw_title.strip()
        if not clean_title:
            continue
        is_ascii = all(ord(c) < 128 for c in clean_title)
        target_langs = ["en"] if is_ascii else wiki_langs
        for wlang in target_langs:
            tasks.append(_probe_one(clean_title, wlang))

    batches = await asyncio.gather(*tasks, return_exceptions=True) if tasks else []
    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for batch in batches:
        if not isinstance(batch, list):
            continue
        for item in batch:
            u = item["url"]
            if u in seen_urls:
                continue
            seen_urls.add(u)
            results.append(item)
            if len(results) >= 16:
                return results
    return results


async def _fetch_commons_candidates(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    queries: list[str],
) -> list[dict[str, str]]:
    """Source 2: Wikimedia Commons Search API with standard 1280px thumbnail width (concurrent)."""

    async def _query_one(clean_q: str) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        params = {
            "action": "query",
            "generator": "search",
            "gsrnamespace": "6",
            "gsrsearch": f"{clean_q} filetype:bitmap|drawing",
            "gsrlimit": "8",
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata",
            "iiurlwidth": WIKIMEDIA_VALID_WIDTH,
            "format": "json",
        }
        try:
            async with sem:
                resp = await client.get("https://commons.wikimedia.org/w/api.php", params=params)
            if resp.status_code != 200:
                return out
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
                dl_url = normalize_wikimedia_thumb_url(
                    str(iinfo.get("thumburl") or iinfo.get("url") or ""), width=1280
                )
                if not dl_url:
                    continue
                extmeta = iinfo.get("extmetadata") or {}
                desc = str((extmeta.get("ImageDescription") or {}).get("value") or "")
                desc = re.sub(r"<[^>]+>", " ", desc)[:240]
                license_short = str(
                    (extmeta.get("LicenseShortName") or {}).get("value") or "CC BY-SA"
                )
                desc_page = str(iinfo.get("descriptionurl") or dl_url)
                out.append(
                    {
                        "url": dl_url,
                        "source_url": desc_page,
                        "title": title,
                        "description": desc,
                        "source": f"Wikimedia Commons ({license_short})",
                    }
                )
        except Exception as exc:
            _log.debug("[Commons Search] Query '%s' error: %s", clean_q, exc)
        return out

    clean_queries = [q.strip() for q in queries[:4] if q and q.strip()]
    batches = (
        await asyncio.gather(*(_query_one(q) for q in clean_queries), return_exceptions=True)
        if clean_queries
        else []
    )
    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for batch in batches:
        if not isinstance(batch, list):
            continue
        for item in batch:
            u = item["url"]
            if u in seen_urls:
                continue
            seen_urls.add(u)
            results.append(item)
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
                src_page = str(item.get("foreign_landing_url") or dl_url)
                seen_urls.add(dl_url)
                results.append(
                    {
                        "url": dl_url,
                        "source_url": src_page,
                        "title": title,
                        "description": "",
                        "source": f"Openverse ({lic})",
                    }
                )
        except Exception as exc:
            _log.debug("[Openverse Search] Query '%s' error: %s", clean_q, exc)

    return results


async def _fetch_optional_keyed_images(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    queries: list[str],
) -> list[dict[str, str]]:
    """Source 4: Optional keyed providers (Brave Images, Unsplash, Pexels, Tavily) if env keys exist."""
    if not queries:
        return []
    q = queries[0].strip()
    if not q:
        return []
    out: list[dict[str, str]] = []

    brave_key = os.getenv("BRAVE_SEARCH_API_KEY")
    if brave_key:
        try:
            async with sem:
                resp = await client.get(
                    "https://api.search.brave.com/res/v1/images/search",
                    params={"q": q, "count": "5", "safesearch": "strict"},
                    headers={"X-Subscription-Token": brave_key, "Accept": "application/json"},
                )
            if resp.status_code == 200:
                for it in resp.json().get("results", []):
                    u = str((it.get("properties") or {}).get("url") or it.get("url") or "")
                    if u.startswith("https://"):
                        out.append(
                            {
                                "url": u,
                                "source_url": str(it.get("url") or u),
                                "title": str(it.get("title") or q),
                                "description": "",
                                "source": f"Brave Images ({it.get('source', 'Web')})",
                            }
                        )
        except Exception:
            pass

    unsplash_key = os.getenv("UNSPLASH_ACCESS_KEY")
    if unsplash_key and len(out) < 4:
        try:
            async with sem:
                resp = await client.get(
                    "https://api.unsplash.com/search/photos",
                    params={"query": q, "per_page": "4"},
                    headers={"Authorization": f"Client-ID {unsplash_key}"},
                )
            if resp.status_code == 200:
                for it in resp.json().get("results", []):
                    u = str((it.get("urls") or {}).get("regular") or "")
                    if u.startswith("https://"):
                        out.append(
                            {
                                "url": u,
                                "source_url": str((it.get("links") or {}).get("html") or u),
                                "title": str(it.get("alt_description") or q),
                                "description": str(it.get("description") or ""),
                                "source": "Unsplash",
                            }
                        )
        except Exception:
            pass

    pexels_key = os.getenv("PEXELS_API_KEY")
    if pexels_key and len(out) < 4:
        try:
            async with sem:
                resp = await client.get(
                    "https://api.pexels.com/v1/search",
                    params={"query": q, "per_page": "4"},
                    headers={"Authorization": pexels_key},
                )
            if resp.status_code == 200:
                for it in resp.json().get("photos", []):
                    u = str((it.get("src") or {}).get("large") or "")
                    if u.startswith("https://"):
                        out.append(
                            {
                                "url": u,
                                "source_url": str(it.get("url") or u),
                                "title": str(it.get("alt") or q),
                                "description": "",
                                "source": "Pexels",
                            }
                        )
        except Exception:
            pass

    return out


def _build_vision_contact_sheet(candidates: list[dict[str, Any]]) -> bytes:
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
            [x0 - 2, y0 - 26, x0 + cell_w + 2, y0 + cell_h + 2],
            outline=(30, 58, 138),
            width=2,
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


async def _vision_pick_candidate(
    candidates: list[dict[str, Any]],
    *,
    topic: str,
    caption: str,
    visual_kind: str,
    must_show: str,
    doc_lang: str,
    search_terms: list[str],
) -> tuple[int | None, bool, str]:
    """Runs Vision Gatekeeper on candidate contact sheet; returns (index_or_none, vision_used, reason)."""
    if not candidates:
        return None, False, "No candidates"

    vision_providers = ai_router.get_providers("vision")
    if not vision_providers:
        return 0, False, "Selected top metadata-verified candidate (vision unavailable)"

    sheet_bytes = _build_vision_contact_sheet(candidates[:3])
    sheet_b64 = base64.b64encode(sheet_bytes).decode("utf-8")
    lang_label = {
        "ru": "русский (допустимы также английские научные подписи или чистые карты без текста)",
        "kz": "казахский/русский/английский",
        "en": "английский",
    }.get(doc_lang, doc_lang)
    meta_lines = "\n".join(
        f"[{i}] Файл: {c['title']} | Описание: {str(c.get('description') or '')[:120]}"
        for i, c in enumerate(candidates[:3])
    )
    prompt = (
        f"Ты — строгий арт-директор научного издательства (Vision Gatekeeper).\n"
        f"На контактном листе кандидаты: {', '.join(f'[{i}]' for i in range(len(candidates[:3])))}.\n"
        f"Тема: «{topic}» | Подпись: «{caption or topic}» | Тип: {visual_kind}\n"
        f"Должно быть показано: «{must_show or caption or topic}» | Допустимый язык: {lang_label}\n"
        f"Метаданные:\n{meta_lines}\n\n"
        f"Отклони карты на нецелевых языках (ar/zh/ja/de/fr/es и т.п.), чёрный фон и посторонние пейзажи/портреты для карт/схем.\n"
        f'Верни СТРОГО JSON: {{"best_index": 0 | 1 | 2 | null, "reason": "кратко"}}'
    )
    try:
        resp_txt = await ai_router.chat_plain(
            prompt=prompt,
            system_prompt='Return ONLY valid JSON: {"best_index": number or null, "reason": "..."}.',
            temperature=0.1,
            max_tokens=900,
            role="vision",
            image_b64=sheet_b64,
        )
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", resp_txt.strip())
        m_idx = re.search(r'"best_index"\s*:\s*(0|1|2|null)', cleaned)
        m_reason = re.search(r'"reason"\s*:\s*"([^"]*)', cleaned)
        if m_idx:
            tok = m_idx.group(1)
            reason = m_reason.group(1) if m_reason else ""
            if tok in ("0", "1", "2"):
                best_idx = int(tok)
                if 0 <= best_idx < len(candidates[:3]):
                    return best_idx, True, reason or "Verified by Vision Gatekeeper"
            return None, True, reason or "Rejected by Vision Gatekeeper"
    except Exception as exc:
        _log.debug("[MediaOrchestrator] Vision check fallback (%s)", exc)

    # Strict multi-keyword fallback if Vision quota unavailable
    stop_words = {
        "diagram",
        "image",
        "photo",
        "chart",
        "graph",
        "figure",
        "illustration",
        "схема",
        "карта",
        "график",
        "рисунок",
        "фото",
    }
    req_words = list(
        dict.fromkeys(
            w.lower()
            for w in re.findall(
                r"[A-Za-zА-Яа-яЁёӘәІіҢңҒғҮүҰұҚқӨөҺһ]{4,}",
                f"{topic} {caption} {' '.join(search_terms)}",
            )
            if w.lower() not in stop_words
        )
    )
    for idx, cand in enumerate(candidates[:3]):
        hay = f"{cand['title']} {cand.get('description', '')}".lower()
        if any(chem in hay for chem in ("quadruplex", "protein_data_bank", "pdb_")):
            continue
        hits = sum(1 for w in req_words if w in hay)
        if (
            hits >= 2
            or (len(req_words) <= 1 and hits == 1)
            or "pubchem" in str(cand.get("source", "")).lower()
        ):
            return idx, False, "Verified by strict metadata keyword match"
    return None, False, "Insufficient metadata overlap while Vision unavailable"


_MEDIA_SCORE_STOP_WORDS = {
    "diagram",
    "image",
    "photo",
    "chart",
    "graph",
    "figure",
    "illustration",
    "picture",
    "scheme",
    "schema",
    "map",
    "схема",
    "карта",
    "график",
    "рисунок",
    "фото",
    "картинка",
    "изображение",
    "строение",
    "формула",
}

_OTHER_PLANET_SPOILERS = (
    "titan",
    "tholins",
    "mars",
    "venus",
    "jupiter",
    "saturn",
    "pluto",
    "exoplanet",
    "титан",
    "марс",
    "венер",
    "юпитер",
    "сатурн",
)

_RU_EN_WIKI_ARTICLES: dict[str, tuple[str, str]] = {
    "атмосфер": ("Атмосфера Земли", "Atmosphere of Earth"),
    "фотосинтез": ("Фотосинтез", "Photosynthesis"),
    "хлоропласт": ("Хлоропласт", "Chloroplast"),
    "митохондр": ("Митохондрия", "Mitochondrion"),
    "закон ома": ("Закон Ома", "Ohm's law"),
    "холодная войн": ("Холодная война", "Cold War"),
    "холодной войн": ("Холодная война", "Cold War"),
    "тригонометр": ("Тригонометрия", "Trigonometry"),
    "казахстан": ("Казахстан", "Geography of Kazakhstan"),
}


def score_image_candidate(
    cand: dict[str, Any],
    *,
    queries: list[str],
    topic: str = "",
    caption: str = "",
    visual_kind: str = "diagram",
    doc_lang: str = "ru",
) -> float:
    """Deterministic metadata/format relevance scorer to prefer clean diagrams/maps over raw camera photos."""
    url_low = urllib.parse.unquote(str(cand.get("url") or "")).lower()
    title_low = str(cand.get("title") or "").lower()
    desc_low = str(cand.get("description") or "").lower()
    src_low = str(cand.get("source") or "").lower()
    title_url = f"{title_low} {url_low}"

    score = 0.0
    # Extract meaningful keyword stems from queries, topic, and caption
    raw_blob = f"{topic} {caption} {' '.join(queries)}".lower()
    tokens = [
        t
        for t in re.findall(r"[a-zа-яёәіңғүұқөһ]{3,}", raw_blob)
        if t not in _MEDIA_SCORE_STOP_WORDS
    ]
    seen_stems: list[str] = []
    for t in tokens:
        stem = t[:5] if len(t) >= 6 else t
        if stem not in seen_stems:
            seen_stems.append(stem)

    for stem in seen_stems[:10]:
        if stem in title_url:
            score += 4.5
        elif stem in desc_low:
            score += 2.2

    if "pubchem" in src_low or "pubchem.ncbi" in url_low:
        score += 12.0 if visual_kind in ("chemical", "diagram", "schema", "auto") else 1.5

    is_svg = ".svg" in title_url
    has_diag_word = any(
        k in f"{title_url} {desc_low}"
        for k in (
            "diagram",
            "layers",
            "profile",
            "structure",
            "cross_section",
            "cross-section",
            "scheme",
            "chart",
            "circuit",
            "cycle",
            "orthographic",
            "physical_map",
            "topographic",
            "схема",
            "слои",
            "диаграмма",
            "строение",
            "құрылым",
        )
    )
    has_space_photo_cues = any(
        k in f"{title_url} {desc_low}"
        for k in (
            "top_of_atmosphere",
            "top of atmosphere",
            "iss",
            "expedition",
            "astronaut",
            "space_shuttle",
            "horizon",
            "sunset",
            "sunrise",
            "moon_from",
            "view_from",
            "viewed_from",
            "spacecraft",
            "nasa_",
        )
    )

    if visual_kind in ("diagram", "schema", "chemical"):
        if is_svg:
            score += 6.5
        elif ".png" in url_low:
            score += 1.5
        if has_diag_word:
            score += 4.5
        if has_space_photo_cues or (".jpg" in url_low and not has_diag_word):
            score -= 6.0 if has_space_photo_cues else 2.0
    elif visual_kind == "map":
        if is_svg:
            score += 5.0
        if any(k in title_url for k in ("map", "карта", "orthographic", "topographic", "physical")):
            score += 4.5
    elif visual_kind == "photo":
        if ".jpg" in url_low or ".jpeg" in url_low:
            score += 3.0
        if has_diag_word and is_svg:
            score -= 2.5

    if doc_lang == "ru" and (
        re.search(r"[-_]ru(?:[-_.)]|$)", title_url) or re.search(r"[а-яё]{3,}", desc_low)
    ):
        score += 2.5
    elif doc_lang == "kz" and (
        re.search(r"[-_]kk(?:[-_.)]|$)", title_url) or re.search(r"[әіңғүұқөһ]{2,}", desc_low)
    ):
        score += 2.5

    if any(
        bad in title_url
        for bad in ("portrait", "statue", "stamp", "coin", "medal", "building", "museum")
    ):
        score -= 5.0

    # Penalize off-planet spoilers (e.g. Titan's tholins) unless explicitly asked
    hay_all = f"{title_url} {desc_low}"
    for pl in _OTHER_PLANET_SPOILERS:
        if pl in hay_all and pl not in raw_blob:
            score -= 14.0
            break

    return round(score, 2)


def _is_pure_pubchem_request(queries: list[str], topic: str, visual_kind: str) -> bool:
    if visual_kind == "chemical":
        return True
    blob = f"{topic} {' '.join(queries)}".lower()
    if any(
        proc in blob
        for proc in (
            "фотосинтез",
            "гликолиз",
            "цикл",
            "реакц",
            "дыхан",
            "метабол",
            "хлоропласт",
            "synthesis",
            "cycle",
            "pathway",
        )
    ):
        return False
    word_count = len(re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", topic or queries[0]))
    return word_count <= 4


async def search_verified_images(
    queries: list[str],
    *,
    visual_kind: str = "diagram",
    language: str = "ru",
    topic: str = "",
    caption: str = "",
    must_show: str = "",
    articles: list[str] | None = None,
    count: int = 1,
    enable_vision: bool = True,
    used_hashes: set[str] | None = None,
    used_urls: set[str] | None = None,
    use_cache: bool = True,
) -> list[MediaImageAsset]:
    """Unified multi-source verified image retrieval across PubChem, Wikipedia REST, Wikimedia, Openverse, and keyed APIs."""
    if os.getenv("KNOWLY_OFFLINE") == "1":
        return []

    expanded_queries = expand_bilingual_image_queries(
        queries, language=language, visual_kind=visual_kind
    )
    if not expanded_queries and not articles:
        return []

    primary_q = expanded_queries[0] if expanded_queries else (articles or [topic])[0]
    cache_key = _make_cache_key("image", primary_q, f"{visual_kind}:{language}:{count}")
    if use_cache:
        cached = _cache_get(cache_key, DEFAULT_CACHE_TTL_IMAGES)
        if isinstance(cached, list) and cached:
            return [
                a
                for a in cached
                if (not used_hashes or a.md5 not in used_hashes)
                and (not used_urls or a.url not in used_urls)
            ][:count]

    sem = asyncio.Semaphore(6)
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json,image/*;q=0.9,*/*;q=0.5"}
    timeout = httpx.Timeout(12.0, connect=5.0)

    raw_pool: list[dict[str, str]] = []
    pubchem_cands: list[dict[str, str]] = []
    async with httpx.AsyncClient(headers=headers, timeout=timeout, follow_redirects=True) as client:
        if visual_kind in ("diagram", "chemical", "schema", "auto"):
            pubchem_cands = await _fetch_pubchem_candidates(client, sem, expanded_queries)

        # Fast-path for single chemical molecule structure requests (avoid 15-20s wiki/commons latency)
        if (
            pubchem_cands
            and count == 1
            and _is_pure_pubchem_request(expanded_queries, topic, visual_kind)
        ):
            fast_stage3: list[dict[str, Any]] = []
            for pc in pubchem_cands[:2]:
                if used_urls and pc["url"] in used_urls:
                    continue
                raw_bytes = await download_image_with_fallback(client, pc["url"], sem=sem)
                if not raw_bytes:
                    continue
                norm = normalize_image_to_rgb_png(raw_bytes, max_width=1350)
                if not norm:
                    continue
                png_bytes, w, h, corner_luma = norm
                if w < 280:
                    continue
                md5_h = hashlib.md5(png_bytes).hexdigest()
                if used_hashes and md5_h in used_hashes:
                    continue
                fast_stage3.append(
                    {
                        **pc,
                        "png_bytes": png_bytes,
                        "width": w,
                        "height": h,
                        "md5": md5_h,
                        "meta_score": 20.0,
                        "corner_luma": corner_luma,
                    }
                )
                break
            if fast_stage3:
                item = fast_stage3[0]
                src_prefix = (
                    "Дереккөз"
                    if language == "kz"
                    else ("Source" if language == "en" else "Источник")
                )
                src_name = item["source"]
                asset = MediaImageAsset(
                    url=item["url"],
                    source_url=item["source_url"],
                    title=item["title"],
                    description=item["description"],
                    source_name=src_name,
                    attribution=f"{src_prefix}: {src_name}",
                    png_bytes=item["png_bytes"],
                    width=item["width"],
                    height=item["height"],
                    md5=item["md5"],
                    vision_verified=True,
                    vision_reason="Verified PubChem NIH chemical structure",
                )
                if used_hashes is not None:
                    used_hashes.add(asset.md5)
                if used_urls is not None:
                    used_urls.add(asset.url)
                if use_cache:
                    _cache_put(cache_key, "image", primary_q, [asset])
                return [asset]

        raw_pool.extend(pubchem_cands)
        if articles:
            wiki_targets = list(articles)
        else:
            wiki_targets = []
            low_all = f"{topic} {' '.join(expanded_queries)}".lower()
            for stem, (ru_art, en_art) in _RU_EN_WIKI_ARTICLES.items():
                if stem in low_all:
                    for cand_art in (ru_art, en_art):
                        if cand_art not in wiki_targets:
                            wiki_targets.append(cand_art)
            for q in expanded_queries[:2]:
                stripped_w = re.sub(
                    r"\b(?:слои|схема|строение|формула|diagram|layers|structure|map)\b",
                    "",
                    q,
                    flags=re.IGNORECASE,
                ).strip()
                cand_w = stripped_w if len(stripped_w) >= 4 else q
                if cand_w and cand_w not in wiki_targets:
                    wiki_targets.append(cand_w)
            wiki_targets = wiki_targets[:3]
        fetch_tasks: list[Any] = []
        if wiki_targets:
            fetch_tasks.append(_fetch_wikipedia_candidates(client, sem, wiki_targets, language))
        if expanded_queries:
            fetch_tasks.append(_fetch_commons_candidates(client, sem, expanded_queries[:3]))

        fetched_groups = (
            await asyncio.gather(*fetch_tasks, return_exceptions=True) if fetch_tasks else []
        )
        for grp in fetched_groups:
            if isinstance(grp, list):
                raw_pool.extend(grp)

        if len(raw_pool) < 4 and expanded_queries:
            extra_groups = await asyncio.gather(
                _fetch_openverse_candidates(client, sem, expanded_queries[:2]),
                _fetch_optional_keyed_images(client, sem, expanded_queries[:2]),
                return_exceptions=True,
            )
            for grp in extra_groups:
                if isinstance(grp, list):
                    raw_pool.extend(grp)

        stage12: list[dict[str, str]] = []
        seen_raw_urls: set[str] = set()
        for cand in raw_pool:
            u = cand["url"]
            if u in seen_raw_urls or (used_urls and u in used_urls):
                continue
            seen_raw_urls.add(u)
            if "pubchem.ncbi" not in u and not passes_media_stage12_filter(
                f"{cand['title']} {u}", cand.get("description", ""), language, visual_kind
            ):
                continue
            cand_scored = dict(cand)
            cand_scored["_score"] = str(
                score_image_candidate(
                    cand,
                    queries=expanded_queries,
                    topic=topic,
                    caption=caption,
                    visual_kind=visual_kind,
                    doc_lang=language,
                )
            )
            stage12.append(cand_scored)

        stage12.sort(key=lambda c: float(c.get("_score", "0")), reverse=True)
        stage12 = stage12[:10]

        async def _download_and_verify(cand: dict[str, Any]) -> dict[str, Any] | None:
            raw_bytes = await download_image_with_fallback(client, cand["url"], sem=sem)
            if not raw_bytes:
                return None
            norm = normalize_image_to_rgb_png(raw_bytes, max_width=1350)
            if not norm:
                return None
            png_bytes, w, h, corner_luma = norm
            min_w = 280 if "pubchem.ncbi" in cand["url"] else 500
            if w < min_w or not (0.42 <= (w / max(h, 1)) <= 2.7):
                return None
            if visual_kind in ("map", "diagram") and corner_luma < 32.0:
                return None
            md5_h = hashlib.md5(png_bytes).hexdigest()
            if used_hashes and md5_h in used_hashes:
                return None
            meta_score = float(cand.get("_score", "0"))
            # Post-download visual background bonus/penalty for schematics vs dark photos
            if visual_kind in ("diagram", "schema"):
                if corner_luma >= 225.0:
                    meta_score += 2.0
                elif corner_luma < 60.0:
                    meta_score -= 4.0
            return {
                **cand,
                "png_bytes": png_bytes,
                "width": w,
                "height": h,
                "md5": md5_h,
                "meta_score": meta_score,
            }

        target_pool = (count + 1) if not enable_vision else max(3, count + 2)
        stage3: list[dict[str, Any]] = []
        batch_size = max(2, min(4, target_pool))
        for start in range(0, len(stage12), batch_size):
            if len(stage3) >= target_pool:
                break
            chunk = stage12[start : start + batch_size]
            dl_results = await asyncio.gather(
                *(_download_and_verify(c) for c in chunk), return_exceptions=True
            )
            for res in dl_results:
                if isinstance(res, dict):
                    stage3.append(res)

    if not stage3:
        return []

    stage3.sort(key=lambda item: float(item.get("meta_score", 0.0)), reverse=True)
    src_prefix = "Дереккөз" if language == "kz" else ("Source" if language == "en" else "Источник")
    winners: list[MediaImageAsset] = []

    if enable_vision and len(stage3) > 0:
        best_idx, used_vis, reason = await _vision_pick_candidate(
            stage3[:3],
            topic=topic or primary_q,
            caption=caption or primary_q,
            visual_kind=visual_kind,
            must_show=must_show,
            doc_lang=language,
            search_terms=expanded_queries,
        )
        ordered = (
            [stage3[best_idx]] + [c for i, c in enumerate(stage3) if i != best_idx]
            if best_idx is not None
            else ([] if used_vis else stage3[:count])
        )
    else:
        used_vis = False
        reason = "Verified by Pillow, relevance score & Stage 1-2 filters"
        ordered = stage3

    for item in ordered[:count]:
        src_name = item.get("source") or "Wikimedia Commons"
        asset = MediaImageAsset(
            url=item["url"],
            source_url=item.get("source_url") or item["url"],
            title=item.get("title") or primary_q,
            description=item.get("description") or "",
            source_name=src_name,
            attribution=f"{src_prefix}: {src_name}",
            png_bytes=item["png_bytes"],
            width=item["width"],
            height=item["height"],
            md5=item["md5"],
            vision_verified=used_vis,
            vision_reason=reason,
        )
        winners.append(asset)
        if used_hashes is not None:
            used_hashes.add(asset.md5)
        if used_urls is not None:
            used_urls.add(asset.url)

    if use_cache and winners:
        _cache_put(cache_key, "image", primary_q, winners)
    return winners


def _parse_duration_text_to_sec(text: str) -> int:
    """Converts YouTube duration strings like '12:34' or '1:05:20' to seconds."""
    clean = str(text or "").strip()
    if not clean or ":" not in clean:
        return 0
    parts = [p for p in clean.split(":") if p.isdigit()]
    if len(parts) == 2:
        return int(parts[0]) * 60 + int(parts[1])
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
    return 0


def parse_youtube_initial_data_videos(
    html_text: str,
    query: str,
    *,
    language: str = "ru",
    max_results: int = 3,
) -> list[MediaVideoAsset]:
    """Parses real YouTube search results cleanly from embedded ytInitialData JSON."""
    m = re.search(r"(?:var\s+)?ytInitialData\s*=\s*(\{.*?\});\s*</script>", html_text, re.DOTALL)
    if not m:
        m = re.search(r'ytInitialData["\']\s*=\s*(\{.*?\});', html_text, re.DOTALL)
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
    except Exception:
        return []

    raw_renderers: list[dict[str, Any]] = []

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            if "videoRenderer" in node and isinstance(node["videoRenderer"], dict):
                raw_renderers.append(node["videoRenderer"])
            else:
                for v in node.values():
                    _walk(v)
        elif isinstance(node, list):
            for it in node:
                _walk(it)

    _walk(data)
    q_tokens = [w.lower() for w in re.findall(r"[a-zA-Zа-яА-ЯёЁәіңғүұқөһ0-9]{3,}", query)]
    bad_title_tokens = (
        "official music video",
        "lyric video",
        "reaction",
        "gameplay",
        "#shorts",
        "tiktok",
        "remix",
        "prank",
        "gta",
        "minecraft",
    )

    scored: list[tuple[float, MediaVideoAsset]] = []
    seen_ids: set[str] = set()
    for vr in raw_renderers[:25]:
        vid = str(vr.get("videoId") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) or vid in seen_ids:
            continue
        seen_ids.add(vid)

        runs = (vr.get("title") or {}).get("runs") or []
        title = "".join(str(r.get("text") or "") for r in runs).strip()
        if not title:
            continue
        low_title = title.lower()
        if any(bad in low_title for bad in bad_title_tokens):
            continue

        len_txt = str((vr.get("lengthText") or {}).get("simpleText") or "").strip()
        dur_sec = _parse_duration_text_to_sec(len_txt)
        # Filter Shorts (<= 60s), live/unknown streams (0s), and marathon (> 90 min)
        if dur_sec and (dur_sec <= 60 or dur_sec > 5400):
            continue
        if not dur_sec and len_txt.upper() in ("SHORTS", "LIVE", "ЭФИР"):
            continue

        owner_runs = (vr.get("ownerText") or {}).get("runs") or []
        channel = "".join(str(r.get("text") or "") for r in owner_runs).strip() or "YouTube"
        views_txt = str(
            (vr.get("shortViewCountText") or vr.get("viewCountText") or {}).get("simpleText") or ""
        ).strip()
        thumbs = ((vr.get("thumbnail") or {}).get("thumbnails")) or []
        thumb_url = str(thumbs[-1].get("url") or "") if thumbs else ""

        score = 0.0
        for tok in q_tokens:
            if tok in low_title:
                score += 2.0
            elif tok in channel.lower():
                score += 0.5
        if any(
            edu in low_title
            for edu in (
                "урок",
                "объясн",
                "лекци",
                "разбор",
                "егэ",
                "ент",
                "explained",
                "course",
                "tutorial",
            )
        ):
            score += 1.5
        if 180 <= dur_sec <= 2400:
            score += 1.0

        scored.append(
            (
                score,
                MediaVideoAsset(
                    video_id=vid,
                    title=title[:140],
                    url=f"https://www.youtube.com/watch?v={vid}",
                    channel=channel[:80],
                    duration_text=len_txt,
                    duration_sec=dur_sec,
                    views_text=views_txt[:40],
                    thumbnail_url=thumb_url,
                    source="YouTube",
                    language=language,
                ),
            )
        )

    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored[:max_results]]


async def search_educational_videos(
    topic: str,
    *,
    language: str = "ru",
    subject: str = "",
    max_results: int = 3,
    use_cache: bool = True,
) -> list[MediaVideoAsset]:
    """Finds verified educational YouTube videos with duration/relevance filtering."""
    if os.getenv("KNOWLY_OFFLINE") == "1" or not str(topic or "").strip():
        return []

    clean_topic = re.sub(
        r"^(?:найди|покажи|скинь|посоветуй|подбери)\s+(?:обучающ[а-я]*\s+)?(?:видео(?:урок|ролик)?|ролик[и]?|ютуб)\s*(?:по|про|о|на\s+тему)?\s*",
        "",
        topic.strip(),
        flags=re.IGNORECASE,
    ).strip(" :.,;?")
    if not clean_topic:
        clean_topic = topic.strip()

    edu_suffix = (
        "урок объяснение"
        if language == "ru"
        else ("сабақ түсіндіру" if language == "kz" else "explained lecture")
    )
    query = f"{clean_topic} {subject} {edu_suffix}".strip()
    cache_key = _make_cache_key("video", clean_topic, f"{subject}:{language}:{max_results}")
    if use_cache:
        cached = _cache_get(cache_key, DEFAULT_CACHE_TTL_SEARCH)
        if isinstance(cached, list) and cached:
            return cached[:max_results]

    results: list[MediaVideoAsset] = []
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8" if language == "ru" else "en-US,en;q=0.9",
    }

    async with httpx.AsyncClient(
        headers=headers, timeout=httpx.Timeout(12.0, connect=5.0), follow_redirects=True
    ) as client:
        # 1. Keyed YouTube Data API v3 if explicitly configured
        yt_key = os.getenv("YOUTUBE_DATA_API_KEY")
        if yt_key:
            try:
                sr = await client.get(
                    "https://www.googleapis.com/youtube/v3/search",
                    params={
                        "part": "snippet",
                        "q": query,
                        "type": "video",
                        "videoEmbeddable": "true",
                        "safeSearch": "strict",
                        "maxResults": str(min(10, max_results * 2)),
                        "key": yt_key,
                    },
                )
                if sr.status_code == 200:
                    for it in sr.json().get("items", []):
                        vid = str((it.get("id") or {}).get("videoId") or "")
                        snip = it.get("snippet") or {}
                        if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
                            results.append(
                                MediaVideoAsset(
                                    video_id=vid,
                                    title=html.unescape(str(snip.get("title") or ""))[:140],
                                    url=f"https://www.youtube.com/watch?v={vid}",
                                    channel=str(snip.get("channelTitle") or "YouTube")[:80],
                                    thumbnail_url=str(
                                        ((snip.get("thumbnails") or {}).get("high") or {}).get(
                                            "url"
                                        )
                                        or ""
                                    ),
                                    source="YouTube Data API",
                                    language=language,
                                )
                            )
            except Exception as exc:
                _log.debug("[MediaOrchestrator] YouTube API search fallback: %s", exc)

        # 2. Keyless YouTube search ytInitialData JSON
        if not results:
            try:
                resp = await client.get(
                    "https://www.youtube.com/results",
                    params={"search_query": query},
                )
                if resp.status_code == 200:
                    results = parse_youtube_initial_data_videos(
                        resp.text, clean_topic, language=language, max_results=max_results
                    )
            except Exception as exc:
                _log.debug("[MediaOrchestrator] YouTube web search error: %s", exc)

    results = results[:max_results]
    if use_cache and results:
        _cache_put(cache_key, "video", clean_topic, results)
    return results


async def fetch_youtube_transcript_or_summary(
    url_or_id: str, preferred_langs: tuple[str, ...] = ("ru", "kk", "en")
) -> dict[str, Any] | None:
    """Extracts verified video title/channel via oEmbed and transcript/captions when available."""
    if os.getenv("KNOWLY_OFFLINE") == "1":
        return None
    raw = str(url_or_id or "").strip()
    m = re.search(
        r"(?:youtube\.com/(?:watch\?[^\s]*v=|shorts/)|youtu\.be/)([A-Za-z0-9_-]{11})", raw
    )
    vid = m.group(1) if m else (raw if re.fullmatch(r"[A-Za-z0-9_-]{11}", raw) else "")
    if not vid:
        return None
    watch_url = f"https://www.youtube.com/watch?v={vid}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )
    }
    title = ""
    channel = ""
    transcript_text = ""
    async with httpx.AsyncClient(
        headers=headers, timeout=httpx.Timeout(10.0, connect=4.0), follow_redirects=True
    ) as client:
        try:
            oe = await client.get(
                "https://www.youtube.com/oembed",
                params={"url": watch_url, "format": "json"},
            )
            if oe.status_code == 200:
                ojson = oe.json()
                title = str(ojson.get("title") or "").strip()
                channel = str(ojson.get("author_name") or "").strip()
        except Exception:
            pass

        try:
            wp = await client.get(watch_url)
            if wp.status_code == 200:
                m_tracks = re.search(r'"captionTracks":(\[.*?\])', wp.text)
                if m_tracks:
                    tracks = json.loads(m_tracks.group(1))
                    chosen_base = ""
                    for pl in preferred_langs:
                        for tr in tracks:
                            if str(tr.get("languageCode", "")).startswith(pl):
                                chosen_base = str(tr.get("baseUrl") or "")
                                break
                        if chosen_base:
                            break
                    if not chosen_base and tracks:
                        chosen_base = str(tracks[0].get("baseUrl") or "")
                    if chosen_base:
                        tr_resp = await client.get(chosen_base)
                        if tr_resp.status_code == 200 and tr_resp.text.strip():
                            root = ET.fromstring(tr_resp.text)
                            lines = [
                                html.unescape("".join(el.itertext())).strip()
                                for el in root.findall(".//text")
                            ]
                            transcript_text = " ".join(line_txt for line_txt in lines if line_txt)[
                                :8000
                            ]
        except Exception:
            pass

    if not title and not transcript_text:
        return None
    return {
        "video_id": vid,
        "url": watch_url,
        "title": title or f"YouTube Video ({vid})",
        "channel": channel or "YouTube",
        "transcript": transcript_text,
    }


def _reconstruct_openalex_abstract(inv_index: dict[str, list[int]] | None) -> str:
    if not isinstance(inv_index, dict) or not inv_index:
        return ""
    words: dict[int, str] = {}
    for token, positions in inv_index.items():
        if isinstance(positions, list):
            for pos in positions:
                words[int(pos)] = str(token)
    if not words:
        return ""
    ordered = [words[k] for k in sorted(words)[:80]]
    return " ".join(ordered)


def _build_scholarly_query(clean_q: str) -> tuple[str, tuple[str, ...]]:
    """Converts RU/KZ academic query into clean English scholarly query + required relevance stems."""
    low = clean_q.lower()
    matched_phrases: list[str] = []
    req_stems: list[str] = []
    for key in sorted(RU_TO_EN_SCHOLARLY_TERMS.keys(), key=len, reverse=True):
        if key in low:
            en_q, stems = RU_TO_EN_SCHOLARLY_TERMS[key]
            matched_phrases.append(en_q)
            for st in stems:
                if st not in req_stems:
                    req_stems.append(st)
            if len(matched_phrases) >= 2:
                break

    if matched_phrases:
        return " ".join(matched_phrases), tuple(req_stems)

    for key in sorted(RU_TO_EN_DOMAIN_TERMS.keys(), key=len, reverse=True):
        if key in low:
            cleaned = re.sub(
                r"\b(?:diagram|map|structure|scheme|profile|geography)\b",
                "",
                RU_TO_EN_DOMAIN_TERMS[key],
                flags=re.IGNORECASE,
            )
            cleaned = re.sub(r"\s+", " ", cleaned).strip()
            toks = tuple(w.lower()[:6] for w in re.findall(r"[A-Za-z]{4,}", cleaned))
            return cleaned or clean_q, toks

    ascii_toks = tuple(w.lower()[:6] for w in re.findall(r"[A-Za-z]{4,}", clean_q))
    if ascii_toks:
        return clean_q, ascii_toks
    ru_toks = tuple(w.lower()[:5] for w in re.findall(r"[А-Яа-яЁёӘәІіҢңҒғҮүҰұҚқӨөҺһ]{4,}", clean_q))
    return clean_q, ru_toks


async def _fetch_wiki_web_sources(
    client: httpx.AsyncClient, wlang: str, clean_q: str
) -> list[MediaWebSource]:
    out: list[MediaWebSource] = []
    try:
        sr = await client.get(
            f"https://{wlang}.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": clean_q[:120],
                "srlimit": "2",
                "format": "json",
            },
        )
        if sr.status_code != 200:
            return out
        hits = (sr.json().get("query") or {}).get("search") or []
        for h in hits[:2]:
            t = str(h.get("title") or "").strip()
            if not t:
                continue
            ex = await client.get(
                f"https://{wlang}.wikipedia.org/w/api.php",
                params={
                    "action": "query",
                    "prop": "extracts",
                    "exintro": 1,
                    "explaintext": 1,
                    "titles": t,
                    "format": "json",
                },
            )
            snip = re.sub(r"<[^>]+>", "", html.unescape(str(h.get("snippet") or "")))
            if ex.status_code == 200:
                pages = (ex.json().get("query") or {}).get("pages") or {}
                for pg in pages.values():
                    if pg.get("extract"):
                        snip = str(pg["extract"])[:520]
                        break
            out.append(
                MediaWebSource(
                    title=f"{t} — Википедия ({wlang.upper()})",
                    url=f"https://{wlang}.wikipedia.org/wiki/{urllib.parse.quote(t.replace(' ', '_'))}",
                    domain=f"{wlang}.wikipedia.org",
                    snippet=snip[:520],
                    source_type="encyclopedia",
                    reliability_score=0.95,
                )
            )
    except Exception:
        return out
    return out


async def _fetch_openalex_web_sources(
    client: httpx.AsyncClient, oa_q: str, req_stems: tuple[str, ...]
) -> list[MediaWebSource]:
    out: list[MediaWebSource] = []
    try:
        oa = await client.get(
            "https://api.openalex.org/works",
            params={"search": oa_q[:120], "per-page": "6"},
        )
        if oa.status_code != 200:
            return out
        for wk in oa.json().get("results", []):
            doi = str(wk.get("doi") or "")
            landing = str((wk.get("primary_location") or {}).get("landing_page_url") or "")
            link = landing or doi or str(wk.get("id") or "")
            title = str(wk.get("title") or "").strip()
            if not link.startswith("http") or not title:
                continue
            abst = _reconstruct_openalex_abstract(wk.get("abstract_inverted_index"))
            hay = f"{title} {abst}".lower()
            # Filter out unrelated mega-cited tools/reviews that lack topic overlap
            if req_stems and not any(st in hay for st in req_stems):
                continue
            dom = urllib.parse.urlsplit(link).hostname or "openalex.org"
            out.append(
                MediaWebSource(
                    title=title[:130],
                    url=link,
                    domain=dom,
                    snippet=abst[:420] or f"Цитирований: {wk.get('cited_by_count', 0)}",
                    source_type="openalex",
                    published_year=str(wk.get("publication_year") or ""),
                    reliability_score=0.97,
                )
            )
            if len(out) >= 2:
                break
    except Exception:
        return out
    return out


async def search_educational_web(
    query: str,
    *,
    language: str = "ru",
    subject: str = "",
    max_results: int = 5,
    use_cache: bool = True,
) -> list[MediaWebSource]:
    """Unified multi-source academic & factual web search across keyed APIs, Wikipedia, OpenAlex, arXiv, and DDG."""
    if os.getenv("KNOWLY_OFFLINE") == "1" or not str(query or "").strip():
        return []

    clean_q = re.sub(
        r"^(?:расскажи(?:\s+про)?|объясни|что\s+такое|кто\s+так(?:ой|ая)|почему|когда|где\s+находится|найди\s+информацию\s+про)\s+",
        "",
        query.strip(),
        flags=re.IGNORECASE,
    ).strip(" :.,;?!\"'")
    if len(clean_q) < 2:
        clean_q = query.strip()

    cache_key = _make_cache_key("web", clean_q, f"{subject}:{language}:{max_results}")
    if use_cache:
        cached = _cache_get(cache_key, DEFAULT_CACHE_TTL_SEARCH)
        if isinstance(cached, list) and cached:
            return cached[:max_results]

    sources: list[MediaWebSource] = []
    seen_urls: set[str] = set()

    def _add_source(src: MediaWebSource) -> None:
        if src.url and src.url not in seen_urls:
            seen_urls.add(src.url)
            sources.append(src)

    headers = {"User-Agent": USER_AGENT, "Accept": "application/json,application/xml;q=0.9"}
    async with httpx.AsyncClient(
        headers=headers, timeout=httpx.Timeout(6.0, connect=3.0), follow_redirects=True
    ) as client:
        # 1. Keyed web search (Tavily / Brave) if configured
        tavily_key = os.getenv("TAVILY_API_KEY")
        if tavily_key:
            try:
                resp = await client.post(
                    "https://api.tavily.com/search",
                    json={"api_key": tavily_key, "query": clean_q, "max_results": max_results},
                )
                if resp.status_code == 200:
                    for it in resp.json().get("results", []):
                        u = str(it.get("url") or "")
                        if u.startswith("https://"):
                            dom = urllib.parse.urlsplit(u).hostname or "web"
                            _add_source(
                                MediaWebSource(
                                    title=str(it.get("title") or clean_q)[:120],
                                    url=u,
                                    domain=dom,
                                    snippet=re.sub(r"\s+", " ", str(it.get("content") or ""))[:450],
                                    source_type="web",
                                    reliability_score=0.9,
                                )
                            )
            except Exception:
                pass

        brave_key = os.getenv("BRAVE_SEARCH_API_KEY")
        if brave_key and len(sources) < max_results:
            try:
                resp = await client.get(
                    "https://api.search.brave.com/res/v1/web/search",
                    params={"q": clean_q, "count": str(max_results), "safesearch": "strict"},
                    headers={"X-Subscription-Token": brave_key, "Accept": "application/json"},
                )
                if resp.status_code == 200:
                    for it in (resp.json().get("web") or {}).get("results", []):
                        u = str(it.get("url") or "")
                        if u.startswith("https://"):
                            dom = urllib.parse.urlsplit(u).hostname or "web"
                            _add_source(
                                MediaWebSource(
                                    title=str(it.get("title") or clean_q)[:120],
                                    url=u,
                                    domain=dom,
                                    snippet=re.sub(
                                        r"<[^>]+>",
                                        " ",
                                        html.unescape(str(it.get("description") or "")),
                                    )[:380],
                                    source_type="web",
                                    reliability_score=0.88,
                                )
                            )
            except Exception:
                pass

        # 2 & 3. Wikipedia extracts + OpenAlex scholarly API concurrently
        wiki_langs = (
            ["kk", "ru", "en"]
            if language == "kz"
            else ([language, "en"] if language != "en" else ["en"])
        )
        oa_q, req_stems = _build_scholarly_query(clean_q)
        web_tasks: list[Any] = [
            _fetch_wiki_web_sources(client, wlang, clean_q) for wlang in wiki_langs
        ]
        web_tasks.append(_fetch_openalex_web_sources(client, oa_q, req_stems))

        web_batches = await asyncio.gather(*web_tasks, return_exceptions=True)
        for batch in web_batches:
            if isinstance(batch, list):
                for item in batch:
                    _add_source(item)

        # 4. arXiv scholarly API for STEM queries (if still need sources)
        if len(sources) < max_results and any(
            k in f"{clean_q} {subject}".lower()
            for k in (
                "физик",
                "матем",
                "информ",
                "квант",
                "алгоритм",
                "нейро",
                "physics",
                "quantum",
                "math",
            )
        ):
            try:
                ax = await client.get(
                    "https://export.arxiv.org/api/query",
                    params={"search_query": f"all:{oa_q[:80]}", "max_results": "2"},
                )
                if ax.status_code == 200:
                    root = ET.fromstring(ax.text)
                    ns = {"atom": "http://www.w3.org/2005/Atom"}
                    for entry in root.findall("atom:entry", ns):
                        title = re.sub(
                            r"\s+", " ", (entry.findtext("atom:title", default="", namespaces=ns))
                        ).strip()
                        summ = re.sub(
                            r"\s+", " ", (entry.findtext("atom:summary", default="", namespaces=ns))
                        ).strip()
                        eid = (entry.findtext("atom:id", default="", namespaces=ns)).strip()
                        if title and eid.startswith("http"):
                            _add_source(
                                MediaWebSource(
                                    title=f"{title[:110]} (arXiv)",
                                    url=eid,
                                    domain="arxiv.org",
                                    snippet=summ[:400],
                                    source_type="arxiv",
                                    reliability_score=0.94,
                                )
                            )
            except Exception:
                pass

    sources = sources[:max_results]
    if use_cache and sources:
        _cache_put(cache_key, "web", clean_q, sources)
    return sources


async def resolve_media_bundle(
    topic: str,
    *,
    subject: str = "",
    language: str = "ru",
    image_queries: list[str] | None = None,
    visual_kind: str = "diagram",
    articles: list[str] | None = None,
    image_count: int = 2,
    video_count: int = 2,
    web_count: int = 4,
    enable_vision: bool = True,
) -> MediaBundle:
    """Fetches a unified multi-modal asset bundle (images + videos + academic web sources) concurrently."""
    if os.getenv("KNOWLY_OFFLINE") == "1":
        return MediaBundle(topic=topic, language=language)

    img_q = image_queries or [topic, f"{topic} {subject}".strip()]
    imgs_task = search_verified_images(
        img_q,
        visual_kind=visual_kind,
        language=language,
        topic=topic,
        articles=articles,
        count=image_count,
        enable_vision=enable_vision,
    )
    vids_task = search_educational_videos(
        topic, language=language, subject=subject, max_results=video_count
    )
    webs_task = search_educational_web(
        topic, language=language, subject=subject, max_results=web_count
    )
    imgs, vids, webs = await asyncio.gather(imgs_task, vids_task, webs_task, return_exceptions=True)
    return MediaBundle(
        topic=topic,
        language=language,
        images=imgs if isinstance(imgs, list) else [],
        videos=vids if isinstance(vids, list) else [],
        web_sources=webs if isinstance(webs, list) else [],
    )
