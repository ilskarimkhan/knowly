"""app/video_agent/broll_harvester.py - Pixabay Video/Photo + Wikimedia/NASA + Playwright B-Roll harvester."""

from __future__ import annotations

import base64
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


def _trim_and_normalize_video(src_mp4: Path, dest_mp4: Path, aspect_ratio: str) -> bool:
    """Trims a 3.4s dynamic highlight clip (skipping 1.0s fade-in) & normalizes to muted H.264."""
    dest_mp4.parent.mkdir(parents=True, exist_ok=True)
    w, h = _target_dims_for_aspect(aspect_ratio)
    vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps=30"

    # Try skipping first 1.0s so slow fade-ins are avoided; retry from 0s if clip is very short.
    for ss in ("1.0", "0.0"):
        try:
            res = ffmpeg_engine.run_ffmpeg(
                [
                    "-ss",
                    ss,
                    "-i",
                    str(src_mp4),
                    "-t",
                    "3.4",
                    "-vf",
                    vf,
                    "-an",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "20",
                    "-pix_fmt",
                    "yuv420p",
                    "-movflags",
                    "+faststart",
                    str(dest_mp4),
                ]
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
    """Uses Gemini Flash Vision via FreeAIRouter to reject blurry, watermarked or off-topic visuals."""
    if _is_offline() or not os.getenv("GEMINI_API_KEY", "").strip():
        return True
    if not image_bytes:
        return False
    try:
        from app.ai_router import FreeAIRouter

        b64 = base64.b64encode(image_bytes).decode("ascii")
        router = FreeAIRouter()
        domain_txt = product_domain or "software productivity"
        head_txt = scene_headline or query
        mood_txt = visual_world_mood or "clean modern high-contrast lighting"
        raw = await router.chat_or_code(
            prompt=(
                f"Evaluate this candidate B-Roll frame for a Product Launch scene.\n"
                f"Product domain: '{domain_txt}'. Target look: '{mood_txt}'.\n"
                f"Scene headline: '{head_txt}'. Search query: '{query}'.\n"
                "Strictly REJECT (approved: false, ok: false) if ANY holds:\n"
                "1. Frame is blurry, out-of-focus, muddy, murky dark grey, or a static still;\n"
                "2. Contains unrelated/random objects (stairs, buildings, skyscrapers, red curtains, spheres/balls, bedrooms, food, pets, sofa, living room, foreign jQuery/legacy code screenshots);\n"
                "3. Contains stock watermarks or overlaid UI/text.\n"
                'Return strict JSON: {"approved": true|false, "ok": true|false, "reason": "short"}'
            ),
            system_prompt="You are a strict Visual Curator. Reply with compact single-line JSON only.",
            role="vision",
            image_b64=b64,
            json_mode=True,
            max_tokens=256,
        )
        text = str(raw or "").lower()
        return (
            '"approved": false' not in text
            and '"approved":false' not in text
            and '"ok": false' not in text
            and '"ok":false' not in text
        )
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
        for tier in ("large", "medium", "small"):
            v = videos.get(tier)
            if isinstance(v, dict) and str(v.get("url") or "").startswith("https://"):
                if int(v.get("width") or 0) >= 720:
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


async def hunt_broll_for_query(
    query: str,
    *,
    public_dir: Path,
    aspect_ratio: str = "16:9",
    vault_dir: Path = VAULT_DIR,
    exclude_files: set[str] | None = None,
    product_domain: str = "",
    scene_headline: str = "",
    visual_world_mood: str = "",
    video_only: bool = True,
) -> dict[str, str] | None:
    """Finds/downloads/trims B-Roll into assets_vault/broll and copies to remotion_studio/public/broll/."""
    clean_q = " ".join(str(query or "").strip().split())
    if not clean_q:
        return None

    excluded = exclude_files if exclude_files is not None else set()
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
        rel_name = f"broll/{c_path.name}"
        if (
            (not video_only or (c_type == "video" and c_path.suffix.lower() == ".mp4"))
            and c_path.exists()
            and c_path.stat().st_size > 10_000
            and rel_name not in excluded
        ):
            dst = pub_broll / c_path.name
            shutil.copy2(c_path, dst)
            excluded.add(rel_name)
            return {
                "mediaType": c_type,
                "mediaFile": rel_name,
                "source": str(cached.get("source") or "vault"),
            }

    if _is_offline():
        return None

    api_key = _pixabay_key()
    async with httpx.AsyncClient(
        timeout=25.0, follow_redirects=True, headers=_HTTP_HEADERS
    ) as client:
        video_candidates: list[dict[str, Any]] = []
        image_candidates: list[dict[str, Any]] = []

        if api_key:
            try:
                video_candidates.extend(
                    await _search_pixabay_videos(
                        clean_q,
                        api_key=api_key,
                        aspect_ratio=aspect_ratio,
                        client=client,
                    )
                )
            except Exception as exc:
                _log.warning("Pixabay video failed: %s", exc)

        # Download and Vision-verify video candidate first (prefer real motion video!)
        for idx, cand in enumerate(video_candidates[:4]):
            try:
                resp = await client.get(cand["url"])
                if (
                    resp.status_code != 200
                    or len(resp.content) < 40_000
                    or len(resp.content) > 35 * 1024 * 1024
                ):
                    continue
                with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tmp:
                    tmp.write(resp.content)
                    raw_mp4 = Path(tmp.name)
                try:
                    trimmed_vault_mp4 = vault_broll / f"{q_hash}_{idx}.mp4"
                    if not _trim_and_normalize_video(raw_mp4, trimmed_vault_mp4, aspect_ratio):
                        continue
                    motion_score = compute_video_motion_score(trimmed_vault_mp4)
                    if motion_score < 1.8:
                        _log.info(
                            "Rejected near-static B-Roll %r (motion=%.2f)", clean_q, motion_score
                        )
                        trimmed_vault_mp4.unlink(missing_ok=True)
                        continue
                    frame_jpg = _extract_first_frame_jpeg(trimmed_vault_mp4)
                    if frame_jpg:
                        sharpness = compute_sharpness_laplacian(frame_jpg)
                        if sharpness < 55.0:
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
                    broll_index[q_hash] = {
                        "query": clean_q,
                        "aspect_ratio": aspect_ratio,
                        "mediaType": "video",
                        "path": str(trimmed_vault_mp4),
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
                ok = _trim_and_normalize_video(raw_pw, trimmed_pw, aspect_ratio)
                raw_pw.unlink(missing_ok=True)
                if not ok:
                    continue
                dst = pub_broll / trimmed_pw.name
                shutil.copy2(trimmed_pw, dst)
                broll_index[q_hash] = {
                    "query": clean_q,
                    "aspect_ratio": aspect_ratio,
                    "mediaType": "video",
                    "path": str(trimmed_pw),
                    "source": pw_item["source"],
                    "updated_at": time.time(),
                }
                index["broll"] = broll_index
                save_vault_index(index, vault_dir)
                return {
                    "mediaType": "video",
                    "mediaFile": f"broll/{dst.name}",
                    "source": pw_item["source"],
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
