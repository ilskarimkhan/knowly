"""app/video_agent/broll_harvester.py - Pixabay Video/Photo + Wikimedia/NASA + Playwright B-Roll harvester."""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from PIL import Image
from scipy.ndimage import laplace

from app import ffmpeg_engine
from app.video_agent.audio_vault import VAULT_DIR, load_vault_index, save_vault_index
from app.video_agent.browser_harvester import harvest_mixkit_coverr_videos
from app.video_agent.schemas import BrollAssetSpec

_log = logging.getLogger("knowly.video_agent.broll_harvester")

VAULT_BROLL_DIR = VAULT_DIR / "broll"
_PIXABAY_VIDEO_URL = "https://pixabay.com/api/videos/"
_PIXABAY_PHOTO_URL = "https://pixabay.com/api/"
_WIKIMEDIA_API_URL = "https://commons.wikimedia.org/w/api.php"
_NASA_MEDIA_URL = "https://images-api.nasa.gov/search"
_OPENVERSE_IMAGE_URL = "https://api.openverse.org/v1/images/"

_HTTP_HEADERS = {
    "User-Agent": "KnowlyVideoStudio/3.0 (educational product launch studio)",
}


def _pixabay_key() -> str:
    return os.getenv("PIXABAY_API_KEY", "").strip()


def _is_offline() -> bool:
    return os.getenv("KNOWLY_OFFLINE", "").strip().lower() in ("1", "true", "yes")


def _query_key(query: str, aspect_ratio: str) -> str:
    norm = " ".join(str(query or "").lower().split())
    raw = f"{norm}|{aspect_ratio}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _target_dims_for_aspect(aspect_ratio: str) -> tuple[int, int]:
    if aspect_ratio == "9:16":
        return 1080, 1920
    if aspect_ratio == "1:1":
        return 1080, 1080
    return 1920, 1080


def _trim_and_normalize_video(
    src_mp4: Path, dest_mp4: Path, aspect_ratio: str, *, target_sec: float = 4.6
) -> bool:
    """Trims a 4.6s dynamic highlight clip (skipping 0.8s fade-in) & normalizes to muted H.264."""
    dest_mp4.parent.mkdir(parents=True, exist_ok=True)
    w, h = _target_dims_for_aspect(aspect_ratio)
    vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps=30"

    for ss in ("0.8", "0.0"):
        try:
            res = ffmpeg_engine.run_ffmpeg(
                [
                    "-ss",
                    ss,
                    "-i",
                    str(src_mp4),
                    "-t",
                    f"{max(3.4, min(6.0, target_sec)):.1f}",
                    "-vf",
                    vf,
                    "-an",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-crf",
                    "22",
                    "-pix_fmt",
                    "yuv420p",
                    "-movflags",
                    "+faststart",
                    str(dest_mp4),
                ],
                timeout=35.0,
            )
            if res.returncode == 0 and dest_mp4.exists() and dest_mp4.stat().st_size > 20_000:
                return True
        except Exception:
            continue
    return False


_BANNED_BROLL_TAGS: tuple[str, ...] = (
    "bed",
    "bedroom",
    "pillow",
    "mattress",
    "sofa",
    "couch",
    "kitchen",
    "food",
    "meal",
    "cat",
    "dog",
    "pet",
    "animal",
    "furniture",
    "living room",
    "hotel",
    "dining",
    "blanket",
)


def _has_banned_tag(meta_text: str) -> bool:
    low = f" {str(meta_text or '').lower()} "
    return any(
        f" {tag} " in low or f",{tag}" in low or f"{tag}," in low or tag in low.split()
        for tag in _BANNED_BROLL_TAGS
    )


def compute_sharpness_laplacian(image_bytes: bytes) -> float:
    """Computes normalized 640px Laplacian variance to reject blurry/out-of-focus B-Roll shots."""
    if not image_bytes:
        return 0.0
    try:
        with Image.open(io.BytesIO(image_bytes)) as im:
            gray = im.convert("L")
            w, h = gray.size
            if w > 640:
                new_h = max(1, int(round(h * 640.0 / w)))
                gray = gray.resize((640, new_h), Image.Resampling.BILINEAR)
            arr = np.asarray(gray, dtype=np.float64)
        return round(float(laplace(arr).var()), 2)
    except Exception:
        return 0.0


async def _vision_accepts_media(
    image_bytes: bytes,
    query: str,
    *,
    product_domain: str = "",
    scene_headline: str = "",
    visual_world_mood: str = "",
) -> bool:
    """Vision QA gate via FreeAIRouter rejecting watermarks, template plates/boxes, or off-topic clips."""
    has_vision_key = bool(
        os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("OPENROUTER_API_KEY", "").strip()
    )
    if _is_offline() or not has_vision_key or not image_bytes:
        return True
    try:
        from app.ai_router import get_ai_router

        head_txt = scene_headline or query
        prompt = (
            f"Evaluate this B-Roll frame for query '{query}' (scene: '{head_txt}', product_context: '{product_domain}').\n"
            "REJECT (approved: false) if ANY of the following holds:\n"
            "1. Unusable severe blur, completely black/white frame, or visible stock watermark/logo;\n"
            "2. Stock video TEMPLATE graphics: embedded empty rectangular boxes, title plates, lower-thirds, motion-graphics card borders, placeholder frames, fake UI frames, or burnt-in overlaid text/subtitles (B-Roll MUST be clean raw full-bleed camera photography/footage);\n"
            "3. Clear domain mismatch to product_context (e.g., audio recording studio/microphones/mixers when product is coffee/kitchenware or coding; bedrooms, messy living rooms, pets, random unrelated clip).\n"
            "Clean raw full-bleed cinematography, shallow depth-of-field, hands, workspaces, hardware, coffee/pour/steam, or coding displays matching product_context are APPROVED.\n"
            'Return strict JSON: {"approved": true|false, "reason": "short"}'
        )
        parsed, meta = await get_ai_router().vision_json(
            image_bytes,
            prompt,
            mime_type="image/jpeg",
            timeout_sec=12.0,
        )
        if meta.get("skipped") or parsed is None:
            _log.warning(
                "B-Roll Vision QA skipped (%s); falling back to motion/sharpness gates",
                meta.get("reason", "unavailable"),
            )
            return True
        if "approved" in parsed:
            return bool(parsed.get("approved"))
        return True
    except Exception:
        return True


def _extract_first_frame_jpeg(mp4_path: Path, ss_sec: str = "1.5") -> bytes:
    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
        jpg = Path(tmp.name)
    try:
        res = ffmpeg_engine.run_ffmpeg(
            ["-ss", ss_sec, "-i", str(mp4_path), "-frames:v", "1", "-q:v", "3", str(jpg)]
        )
        if res.returncode == 0 and jpg.exists():
            return jpg.read_bytes()
    except Exception:
        return b""
    finally:
        jpg.unlink(missing_ok=True)
    return b""


def compute_video_motion_score(mp4_path: Path) -> float:
    """Computes inter-frame luminance diff (optical-flow proxy) across 0.4s/1.4s/2.4s frames."""
    arrays: list[np.ndarray] = []
    for ss in ("0.4", "1.4", "2.4"):
        raw_jpg = _extract_first_frame_jpeg(mp4_path, ss_sec=ss)
        if not raw_jpg:
            continue
        try:
            with Image.open(io.BytesIO(raw_jpg)) as im:
                gray = im.convert("L").resize((160, 90), Image.Resampling.BILINEAR)
                arrays.append(np.asarray(gray, dtype=np.float32))
        except Exception:
            continue
    if len(arrays) < 2:
        return 0.0
    diffs = [float(np.mean(np.abs(arrays[i + 1] - arrays[i]))) for i in range(len(arrays) - 1)]
    return round(max(diffs) if diffs else 0.0, 2)


async def _search_pixabay_videos(
    query: str,
    *,
    api_key: str,
    aspect_ratio: str,
    client: httpx.AsyncClient,
) -> list[dict[str, Any]]:
    resp = await client.get(
        _PIXABAY_VIDEO_URL,
        params={
            "key": api_key,
            "q": query,
            "per_page": 8,
            "safesearch": "true",
        },
    )
    if resp.status_code != 200:
        _log.warning("Pixabay video search HTTP %s for %r", resp.status_code, query)
        return []

    hits = (resp.json() or {}).get("hits") or []
    candidates: list[dict[str, Any]] = []
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        videos = hit.get("videos") or {}
        chosen = None
        v_med = videos.get("medium")
        if isinstance(v_med, dict) and str(v_med.get("url") or "").startswith("https://"):
            if max(int(v_med.get("width") or 0), int(v_med.get("height") or 0)) >= 960:
                chosen = v_med
        if chosen is None:
            for tier in ("large", "small"):
                v = videos.get(tier)
                if isinstance(v, dict) and str(v.get("url") or "").startswith("https://"):
                    if max(int(v.get("width") or 0), int(v.get("height") or 0)) >= 720:
                        size_bytes = int(v.get("size") or 0)
                        if tier == "large" and size_bytes > 20 * 1024 * 1024:
                            continue
                        chosen = v
                        break
        if not chosen:
            continue
        w = int(chosen.get("width") or 0)
        h = int(chosen.get("height") or 0)
        tags_title = str(hit.get("tags") or query)
        if _has_banned_tag(tags_title):
            continue
        is_portrait = h > w
        want_portrait = aspect_ratio == "9:16"
        score = 10 if (is_portrait == want_portrait) else 3
        candidates.append(
            {
                "url": str(chosen["url"]),
                "source": "pixabay_video",
                "mediaType": "video",
                "title": tags_title,
                "score": score,
            }
        )
    candidates.sort(key=lambda x: x["score"], reverse=True)
    return candidates


async def _search_wikimedia_commons_videos(
    query: str,
    *,
    client: httpx.AsyncClient,
) -> list[dict[str, Any]]:
    """Searches Wikimedia Commons for free .webm/.mp4/.ogv stock video clips."""
    out: list[dict[str, Any]] = []
    try:
        resp = await client.get(
            _WIKIMEDIA_API_URL,
            params={
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": f"{query} filetype:video",
                "gsrnamespace": "6",
                "gsrlimit": "8",
                "prop": "imageinfo",
                "iiprop": "url|size|mime",
            },
        )
        if resp.status_code != 200:
            return out
        pages = (((resp.json() or {}).get("query") or {}).get("pages")) or {}
        for page in pages.values():
            infos = page.get("imageinfo") or []
            if not infos:
                continue
            info = infos[0]
            url = str(info.get("url") or "").strip()
            mime = str(info.get("mime") or "").lower()
            w = int(info.get("width") or 0)
            size_b = int(info.get("size") or 0)
            title = str(page.get("title") or query)
            if _has_banned_tag(title):
                continue
            if not url.startswith("https://"):
                continue
            if not (url.lower().endswith((".mp4", ".webm", ".ogv")) or "video/" in mime):
                continue
            if w and w < 640:
                continue
            if size_b and size_b > 40 * 1024 * 1024:
                continue
            out.append(
                {
                    "url": url,
                    "source": "wikimedia_video",
                    "mediaType": "video",
                    "title": title,
                    "score": 5 if w >= 1280 else 2,
                }
            )
    except Exception as exc:
        _log.debug("Wikimedia Commons video search skipped (%s): %s", query, exc)
    out.sort(key=lambda x: x["score"], reverse=True)
    return out


async def _search_pixabay_photos(
    query: str,
    *,
    api_key: str,
    aspect_ratio: str,
    client: httpx.AsyncClient,
) -> list[dict[str, Any]]:
    orientation = "vertical" if aspect_ratio == "9:16" else "horizontal"
    resp = await client.get(
        _PIXABAY_PHOTO_URL,
        params={
            "key": api_key,
            "q": query,
            "image_type": "photo",
            "orientation": orientation,
            "min_width": 1080 if aspect_ratio == "9:16" else 1280,
            "per_page": 8,
            "safesearch": "true",
        },
    )
    if resp.status_code != 200:
        return []
    out: list[dict[str, Any]] = []
    for hit in (resp.json() or {}).get("hits") or []:
        if not isinstance(hit, dict):
            continue
        tags_title = str(hit.get("tags") or query)
        if _has_banned_tag(tags_title):
            continue
        url = str(hit.get("largeImageURL") or hit.get("webformatURL") or "").strip()
        if url.startswith("https://"):
            out.append(
                {
                    "url": url,
                    "source": "pixabay_photo",
                    "mediaType": "image",
                    "title": tags_title,
                }
            )
    return out


async def _search_open_media_fallback(
    query: str,
    *,
    aspect_ratio: str,
    client: httpx.AsyncClient,
) -> list[dict[str, Any]]:
    """Tries NASA Media Video/Image API, Wikimedia Commons, and Openverse CC photos."""
    out: list[dict[str, Any]] = []

    # 1. NASA Image & Video Library
    try:
        nasa_resp = await client.get(
            _NASA_MEDIA_URL,
            params={"q": query, "media_type": "image"},
        )
        if nasa_resp.status_code == 200:
            items = (((nasa_resp.json() or {}).get("collection") or {}).get("items")) or []
            for item in items[:4]:
                links = item.get("links") or []
                for lk in links:
                    href = str(lk.get("href") or "")
                    if href.startswith("https://") and href.lower().endswith(
                        (".jpg", ".jpeg", ".png")
                    ):
                        out.append(
                            {
                                "url": href,
                                "source": "nasa_media",
                                "mediaType": "image",
                                "title": query,
                            }
                        )
                        break
    except Exception:
        pass

    # 2. Wikimedia Commons high-res photos
    if len(out) < 3:
        try:
            wiki_resp = await client.get(
                _WIKIMEDIA_API_URL,
                params={
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": f"{query} filetype:bitmap",
                    "gsrnamespace": "6",
                    "gsrlimit": "6",
                    "prop": "imageinfo",
                    "iiprop": "url|size",
                    "iiurlwidth": "1440",
                },
            )
            if wiki_resp.status_code == 200:
                pages = (((wiki_resp.json() or {}).get("query") or {}).get("pages")) or {}
                for page in pages.values():
                    infos = page.get("imageinfo") or []
                    if not infos:
                        continue
                    info = infos[0]
                    url = str(info.get("thumburl") or info.get("url") or "")
                    if url.startswith("https://") and not url.lower().endswith(".svg"):
                        out.append(
                            {
                                "url": url,
                                "source": "wikimedia_commons",
                                "mediaType": "image",
                                "title": str(page.get("title") or query),
                            }
                        )
        except Exception:
            pass

    # 3. Openverse zero-key CC photos
    if len(out) < 3:
        try:
            aspect_filter = "tall" if aspect_ratio == "9:16" else "wide"
            ov_resp = await client.get(
                _OPENVERSE_IMAGE_URL,
                params={"q": query, "aspect_ratio": aspect_filter, "page_size": "6"},
            )
            if ov_resp.status_code == 200:
                for it in (ov_resp.json() or {}).get("results") or []:
                    u = str(it.get("url") or "")
                    if u.startswith("https://") and not u.lower().endswith(".svg"):
                        out.append(
                            {
                                "url": u,
                                "source": "openverse",
                                "mediaType": "image",
                                "title": str(it.get("title") or query),
                            }
                        )
        except Exception:
            pass

    return out


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _domain_fallback_pool(topic_context: str) -> list[str]:
    low = (topic_context or "").lower()
    if any(
        k in low for k in ("coffee", "espresso", "brew", "barista", "кофе", "кофевар", "эспрессо")
    ):
        return [
            "espresso extraction crema close up",
            "pouring hot coffee steam dark background",
            "artisan ceramic coffee cup morning",
            "barista pouring latte macro",
        ]
    if any(
        k in low
        for k in ("code", "vibe", "dev", "software", "ai", "terminal", "кодинг", "разработ", "иде")
    ):
        return [
            "developer typing laptop dark room",
            "programming monitor code screen",
            "hands mechanical keyboard close up",
            "modern minimalist dark workspace desk",
        ]
    return [
        "sleek minimalist hardware close up",
        "modern industrial design studio lighting",
        "hands operating futuristic gadget close up",
    ]


async def hunt_broll_for_query(
    query: str,
    *,
    public_dir: Path,
    aspect_ratio: str = "16:9",
    vault_dir: Path = VAULT_DIR,
    exclude_files: set[str] | None = None,
    exclude_urls: set[str] | None = None,
    exclude_hashes: set[str] | None = None,
    product_domain: str = "",
    scene_headline: str = "",
    visual_world_mood: str = "",
    video_only: bool = True,
    prefetched_candidates: list[dict[str, Any]] | None = None,
) -> dict[str, str] | None:
    """Finds/downloads/trims B-Roll into assets_vault/broll and copies to remotion_studio/public/broll/."""
    clean_q = " ".join(str(query or "").strip().split())
    if not clean_q:
        return None

    excluded = exclude_files if exclude_files is not None else set()
    used_urls = exclude_urls if exclude_urls is not None else set()
    used_hashes = exclude_hashes if exclude_hashes is not None else set()
    vault_broll = vault_dir / "broll"
    vault_broll.mkdir(parents=True, exist_ok=True)
    pub_broll = public_dir / "broll"
    pub_broll.mkdir(parents=True, exist_ok=True)

    q_hash = _query_key(clean_q, aspect_ratio)
    index = load_vault_index(vault_dir)
    broll_index: dict[str, Any] = dict(index.get("broll") or {})

    cached = broll_index.get(q_hash)
    if isinstance(cached, dict):
        c_path = Path(str(cached.get("path") or ""))
        c_type = str(cached.get("mediaType") or "video")
        c_url = str(cached.get("source_url") or "")
        rel_name = f"broll/{c_path.name}"
        if (
            (not video_only or (c_type == "video" and c_path.suffix.lower() == ".mp4"))
            and c_path.exists()
            and c_path.stat().st_size > 10_000
            and rel_name not in excluded
            and (not c_url or c_url not in used_urls)
        ):
            c_hash = str(cached.get("content_hash") or "") or _file_sha256(c_path)
            if c_hash not in used_hashes:
                dst = pub_broll / c_path.name
                shutil.copy2(c_path, dst)
                excluded.add(rel_name)
                used_hashes.add(c_hash)
                if c_url:
                    used_urls.add(c_url)
                return {
                    "mediaType": c_type,
                    "mediaFile": rel_name,
                    "source": str(cached.get("source") or "vault"),
                    "sourceUrl": c_url,
                    "contentHash": c_hash,
                }

    if _is_offline():
        return None

    api_key = _pixabay_key()
    async with httpx.AsyncClient(
        timeout=25.0, follow_redirects=True, headers=_HTTP_HEADERS
    ) as client:
        video_candidates: list[dict[str, Any]] = list(prefetched_candidates or [])
        image_candidates: list[dict[str, Any]] = []

        if api_key and not video_candidates:
            for q_try in _expand_video_query_variants(clean_q):
                try:
                    found = await _search_pixabay_videos(
                        q_try,
                        api_key=api_key,
                        aspect_ratio=aspect_ratio,
                        client=client,
                    )
                    video_candidates.extend(found)
                    if len(video_candidates) >= 4:
                        break
                except Exception as exc:
                    _log.warning("Pixabay video failed: %s", exc)

        if len(video_candidates) < 2:
            for q_try in _expand_video_query_variants(clean_q)[:2]:
                wiki_vids = await _search_wikimedia_commons_videos(q_try, client=client)
                video_candidates.extend(wiki_vids)
                if video_candidates:
                    break

        # Download and Vision-verify video candidate first (prefer real motion video!)
        for idx, cand in enumerate(video_candidates[:4]):
            try:
                cand_url = str(cand.get("url") or "")
                if not cand_url or cand_url in used_urls:
                    continue
                resp = await client.get(cand_url)
                if (
                    resp.status_code != 200
                    or len(resp.content) < 40_000
                    or len(resp.content) > 22 * 1024 * 1024
                ):
                    continue
                src_ext = (
                    ".webm"
                    if ".webm" in cand_url.lower()
                    else (".ogv" if ".ogv" in cand_url.lower() else ".mp4")
                )
                with tempfile.NamedTemporaryFile(suffix=src_ext, delete=False) as tmp:
                    tmp.write(resp.content)
                    raw_mp4 = Path(tmp.name)
                try:
                    trimmed_vault_mp4 = vault_broll / f"{q_hash}_{idx}.mp4"
                    ok_trim = await asyncio.to_thread(
                        _trim_and_normalize_video, raw_mp4, trimmed_vault_mp4, aspect_ratio
                    )
                    if not ok_trim:
                        continue
                    c_hash = _file_sha256(trimmed_vault_mp4)
                    if c_hash in used_hashes:
                        _log.info("Rejected duplicate hash B-Roll for %r", clean_q)
                        trimmed_vault_mp4.unlink(missing_ok=True)
                        continue
                    motion_score = await asyncio.to_thread(
                        compute_video_motion_score, trimmed_vault_mp4
                    )
                    if motion_score < 1.2:
                        _log.info(
                            "Rejected near-static B-Roll %r (motion=%.2f)", clean_q, motion_score
                        )
                        trimmed_vault_mp4.unlink(missing_ok=True)
                        continue
                    frame_jpg = await asyncio.to_thread(
                        _extract_first_frame_jpeg, trimmed_vault_mp4
                    )
                    if frame_jpg:
                        with Image.open(io.BytesIO(frame_jpg)) as luma_im:
                            mean_luma = float(
                                np.mean(np.asarray(luma_im.convert("L"), dtype=np.float32))
                            )
                        if mean_luma < 14.0:
                            _log.info(
                                "Rejected pitch-black video %r (luma=%.1f)", clean_q, mean_luma
                            )
                            trimmed_vault_mp4.unlink(missing_ok=True)
                            continue
                        sharpness = compute_sharpness_laplacian(frame_jpg)
                        if sharpness < 18.0:
                            _log.info(
                                "Rejected blurry video %r (sharpness=%.1f)", clean_q, sharpness
                            )
                            trimmed_vault_mp4.unlink(missing_ok=True)
                            continue
                        if not await _vision_accepts_media(
                            frame_jpg,
                            clean_q,
                            product_domain=product_domain,
                            scene_headline=scene_headline,
                            visual_world_mood=visual_world_mood,
                        ):
                            trimmed_vault_mp4.unlink(missing_ok=True)
                            continue
                    dst = pub_broll / trimmed_vault_mp4.name
                    shutil.copy2(trimmed_vault_mp4, dst)
                    rel_vid = f"broll/{dst.name}"
                    excluded.add(rel_vid)
                    used_urls.add(cand_url)
                    used_hashes.add(c_hash)
                    broll_index[q_hash] = {
                        "query": clean_q,
                        "aspect_ratio": aspect_ratio,
                        "mediaType": "video",
                        "path": str(trimmed_vault_mp4),
                        "source_url": cand_url,
                        "content_hash": c_hash,
                        "motion_score": motion_score,
                        "source": cand["source"],
                        "updated_at": time.time(),
                    }
                    index["broll"] = broll_index
                    save_vault_index(index, vault_dir)
                    return {
                        "mediaType": "video",
                        "mediaFile": rel_vid,
                        "source": cand["source"],
                        "sourceUrl": cand_url,
                        "contentHash": c_hash,
                    }
                finally:
                    raw_mp4.unlink(missing_ok=True)
            except Exception:
                continue

        # Playwright fallback on Mixkit / Coverr if Pixabay Video found nothing usable
        try:
            pw_clips = await harvest_mixkit_coverr_videos(clean_q, vault_broll, max_results=2)
            for idx, pw_item in enumerate(pw_clips):
                raw_pw = Path(pw_item["path"])
                trimmed_pw = vault_broll / f"{q_hash}_pw_{idx}.mp4"
                ok = await asyncio.to_thread(
                    _trim_and_normalize_video, raw_pw, trimmed_pw, aspect_ratio
                )
                raw_pw.unlink(missing_ok=True)
                if not ok:
                    continue
                c_hash = _file_sha256(trimmed_pw)
                if c_hash in used_hashes:
                    trimmed_pw.unlink(missing_ok=True)
                    continue
                frame_jpg = await asyncio.to_thread(_extract_first_frame_jpeg, trimmed_pw)
                if frame_jpg:
                    with Image.open(io.BytesIO(frame_jpg)) as luma_im:
                        mean_luma = float(
                            np.mean(np.asarray(luma_im.convert("L"), dtype=np.float32))
                        )
                    if mean_luma < 14.0:
                        _log.info(
                            "Rejected pitch-black PW video %r (luma=%.1f)", clean_q, mean_luma
                        )
                        trimmed_pw.unlink(missing_ok=True)
                        continue
                if frame_jpg and not await _vision_accepts_media(
                    frame_jpg,
                    clean_q,
                    product_domain=product_domain,
                    scene_headline=scene_headline,
                    visual_world_mood=visual_world_mood,
                ):
                    trimmed_pw.unlink(missing_ok=True)
                    continue
                dst = pub_broll / trimmed_pw.name
                shutil.copy2(trimmed_pw, dst)
                rel_pw = f"broll/{dst.name}"
                excluded.add(rel_pw)
                used_hashes.add(c_hash)
                broll_index[q_hash] = {
                    "query": clean_q,
                    "aspect_ratio": aspect_ratio,
                    "mediaType": "video",
                    "path": str(trimmed_pw),
                    "content_hash": c_hash,
                    "source": pw_item["source"],
                    "updated_at": time.time(),
                }
                index["broll"] = broll_index
                save_vault_index(index, vault_dir)
                return {
                    "mediaType": "video",
                    "mediaFile": rel_pw,
                    "source": pw_item["source"],
                    "contentHash": c_hash,
                }
        except Exception:
            pass

        if video_only:
            return None

        # Fallback to Pixabay Photo + NASA + Wikimedia Commons + Openverse
        if api_key:
            try:
                image_candidates.extend(
                    await _search_pixabay_photos(
                        clean_q,
                        api_key=api_key,
                        aspect_ratio=aspect_ratio,
                        client=client,
                    )
                )
            except Exception:
                pass
        if not image_candidates:
            image_candidates.extend(
                await _search_open_media_fallback(
                    clean_q,
                    aspect_ratio=aspect_ratio,
                    client=client,
                )
            )

        for idx, cand in enumerate(image_candidates[:5]):
            try:
                resp = await client.get(cand["url"])
                if resp.status_code != 200 or len(resp.content) < 15_000:
                    continue
                sharpness = compute_sharpness_laplacian(resp.content)
                if sharpness < 70.0:
                    _log.info("Rejected blurry photo %r (sharpness=%.1f)", clean_q, sharpness)
                    continue
                if not await _vision_accepts_media(
                    resp.content,
                    clean_q,
                    product_domain=product_domain,
                    scene_headline=scene_headline,
                    visual_world_mood=visual_world_mood,
                ):
                    continue
                ext = ".png" if cand["url"].lower().endswith(".png") else ".jpg"
                vault_img = vault_broll / f"{q_hash}_{idx}{ext}"
                vault_img.write_bytes(resp.content)
                dst = pub_broll / vault_img.name
                shutil.copy2(vault_img, dst)
                broll_index[q_hash] = {
                    "query": clean_q,
                    "aspect_ratio": aspect_ratio,
                    "mediaType": "image",
                    "path": str(vault_img),
                    "source": cand["source"],
                    "updated_at": time.time(),
                }
                index["broll"] = broll_index
                save_vault_index(index, vault_dir)
                return {
                    "mediaType": "image",
                    "mediaFile": f"broll/{dst.name}",
                    "source": cand["source"],
                }
            except Exception:
                continue

    return None


def _expand_video_query_variants(query: str) -> list[str]:
    words = [w for w in str(query or "").strip().split() if w]
    variants = [" ".join(words)]
    if len(words) >= 4:
        variants.append(" ".join(words[:3]))
    if len(words) >= 3:
        variants.append(" ".join(words[:2]))
    return list(dict.fromkeys(v for v in variants if v))


async def harvest_real_broll_for_job(
    slots: list[dict[str, str]],
    *,
    job_id: str,
    public_dir: Path,
    aspect_ratio: str = "16:9",
    topic_context: str = "",
    visual_mood: str = "",
    vault_dir: Path = VAULT_DIR,
) -> dict[str, BrollAssetSpec]:
    """Downloads real sharp .mp4 B-Roll clips per slot into public/broll/<job_id>/ without URL or SHA-256 duplicates."""
    job_broll_dir = public_dir / "broll" / job_id
    job_broll_dir.mkdir(parents=True, exist_ok=True)
    exclude_files: set[str] = set()
    used_sources: set[str] = set()
    used_urls: set[str] = set()
    used_hashes: set[str] = set()
    out: dict[str, BrollAssetSpec] = {}
    w, h = _target_dims_for_aspect(aspect_ratio)
    fallback_pool = _domain_fallback_pool(topic_context)

    prefetched_by_query: dict[str, list[dict[str, Any]]] = {}
    api_key = _pixabay_key()
    if slots and not _is_offline() and api_key:
        unique_queries: list[str] = []
        for slot in slots:
            clean_slot_q = " ".join(str(slot.get("query") or "").strip().split())
            if clean_slot_q and clean_slot_q not in unique_queries:
                unique_queries.append(clean_slot_q)
        if unique_queries:
            try:
                async with httpx.AsyncClient(
                    timeout=20.0, follow_redirects=True, headers=_HTTP_HEADERS
                ) as prefetch_client:

                    async def _fetch_slot_candidates(q: str) -> tuple[str, list[dict[str, Any]]]:
                        cands: list[dict[str, Any]] = []
                        for q_try in _expand_video_query_variants(q)[:2]:
                            try:
                                found = await _search_pixabay_videos(
                                    q_try,
                                    api_key=api_key,
                                    aspect_ratio=aspect_ratio,
                                    client=prefetch_client,
                                )
                                cands.extend(found)
                                if len(cands) >= 4:
                                    break
                            except Exception as exc:
                                _log.debug("Prefetch Pixabay query %r failed: %s", q_try, exc)
                        return q, cands

                    prefetch_results = await asyncio.gather(
                        *[_fetch_slot_candidates(q) for q in unique_queries],
                        return_exceptions=True,
                    )
                    for item in prefetch_results:
                        if isinstance(item, tuple):
                            q_key, cands = item
                            if cands:
                                prefetched_by_query[q_key] = cands
            except Exception as exc:
                _log.debug("Parallel Pixabay prefetch skipped: %s", exc)

    for slot_idx, slot in enumerate(slots):
        slot_id = str(slot.get("slot_id") or f"slot_{len(out) + 1}")
        query = " ".join(str(slot.get("query") or "").strip().split())
        headline = str(slot.get("headline") or query)
        if not query:
            continue

        queries_to_try = [
            query,
            fallback_pool[slot_idx % len(fallback_pool)],
            fallback_pool[(slot_idx + 1) % len(fallback_pool)],
        ]

        hit = None
        for q_try in queries_to_try:
            hit = await hunt_broll_for_query(
                q_try,
                public_dir=public_dir,
                aspect_ratio=aspect_ratio,
                vault_dir=vault_dir,
                exclude_files=exclude_files,
                exclude_urls=used_urls,
                exclude_hashes=used_hashes,
                product_domain=topic_context,
                scene_headline=headline,
                visual_world_mood=visual_mood,
                video_only=True,
                prefetched_candidates=prefetched_by_query.get(q_try),
            )
            if hit and hit.get("mediaType") == "video" and hit.get("mediaFile"):
                query = q_try
                break
        if not hit or hit.get("mediaType") != "video" or not hit.get("mediaFile"):
            continue

        src_rel = str(hit["mediaFile"]).replace("\\", "/")
        src_path = public_dir / src_rel
        if not src_path.is_file() or src_rel in used_sources:
            continue
        c_hash = str(hit.get("contentHash") or "") or _file_sha256(src_path)
        if c_hash in used_hashes and hit.get("contentHash") != c_hash:
            continue
        used_sources.add(src_rel)
        used_hashes.add(c_hash)
        if hit.get("sourceUrl"):
            used_urls.add(str(hit["sourceUrl"]))

        dest_name = f"{slot_id}.mp4"
        dest_path = job_broll_dir / dest_name
        shutil.copy2(src_path, dest_path)

        dur_sec = 4.6
        try:
            probe = ffmpeg_engine.probe_media(dest_path)
            if probe.duration_ms > 0:
                dur_sec = round(probe.duration_ms / 1000.0, 2)
            w = probe.width or w
            h = probe.height or h
        except Exception:
            pass

        motion = compute_video_motion_score(dest_path)
        jpg = _extract_first_frame_jpeg(dest_path)
        sharp = compute_sharpness_laplacian(jpg) if jpg else 0.0

        out[slot_id] = BrollAssetSpec(
            slot_id=slot_id,
            query=query,
            media_file=f"broll/{job_id}/{dest_name}",
            duration_sec=dur_sec,
            width=w,
            height=h,
            source=str(hit.get("source") or "pixabay_video"),
            motion_score=motion,
            sharpness_score=sharp,
        )

    return out
