"""app/video_agent/reference_fetcher.py - Download reference product launch videos via yt-dlp."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from app import ffmpeg_engine

_log = logging.getLogger("knowly.video_agent.reference_fetcher")

REPO_ROOT = Path(__file__).resolve().parents[2]
REFERENCES_DIR = REPO_ROOT / "references"
RAW_DIR = REFERENCES_DIR / "raw"
URLS_FILE = REFERENCES_DIR / "urls.txt"
MANIFEST_PATH = RAW_DIR / "manifest.json"

DEFAULT_SEARCH_TARGETS: list[tuple[str, str]] = [
    ("linear_agents", "ytsearch1:Linear Introducing Linear for Agents"),
    ("apple_dont_blink", "ytsearch1:Apple Don't Blink official"),
    ("notion_calendar", "ytsearch1:Notion Meet Notion Calendar"),
    ("framer_launch", "ytsearch1:Framer launch video official"),
    ("raycast_launch", "ytsearch1:Raycast product launch video"),
    ("stripe_checkout", "ytsearch1:Stripe Checkout launch video"),
    ("cursor_launch", "ytsearch1:Cursor AI product launch"),
    ("anthropic_claude", "ytsearch1:Anthropic Claude launch video"),
]


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip().lower()).strip("_")
    return cleaned[:48] or f"ref_{hashlib.sha1(text.encode('utf-8')).hexdigest()[:8]}"


def load_user_urls(urls_file: Path = URLS_FILE) -> list[tuple[str, str]]:
    """Parses optional user-added URLs from references/urls.txt (`url` or `slug | url`)."""
    if not urls_file.is_file():
        return []
    out: list[tuple[str, str]] = []
    seen_slugs: set[str] = set()
    for raw_line in urls_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "|" in line:
            left, right = line.split("|", 1)
            slug = _slugify(left)
            url = right.strip()
        else:
            url = line
            vid_m = re.search(r"[?&]v=([a-zA-Z0-9_-]{6,})|youtu\.be/([a-zA-Z0-9_-]{6,})", url)
            token = (vid_m.group(1) or vid_m.group(2)) if vid_m else url.rstrip("/").split("/")[-1]
            slug = _slugify(f"user_{token}")
        if not url:
            continue
        base_slug = slug
        suffix = 2
        while slug in seen_slugs:
            slug = f"{base_slug}_{suffix}"
            suffix += 1
        seen_slugs.add(slug)
        out.append((slug, url))
    return out


def _ffmpeg_location() -> str | None:
    try:
        return str(Path(ffmpeg_engine.get_ffmpeg_bin()).resolve())
    except Exception:
        return None


def _merge_split_downloads(slug: str, *, raw_dir: Path) -> bool:
    """Merges yt-dlp unmerged video+audio fragments (`slug.f*.mp4` + `slug.f*.m4a`) into `slug.mp4`."""
    target_mp4 = raw_dir / f"{slug}.mp4"
    if target_mp4.is_file() and target_mp4.stat().st_size > 50_000:
        return True
    v_cands = sorted(
        [p for p in raw_dir.glob(f"{slug}.f*.mp4") if p.stat().st_size > 50_000],
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    a_cands = sorted(
        [
            p
            for p in list(raw_dir.glob(f"{slug}.f*.m4a")) + list(raw_dir.glob(f"{slug}.f*.mp4"))
            if p.suffix.lower() == ".m4a" and p.stat().st_size > 4096
        ],
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    if not v_cands:
        return False

    v_src = v_cands[0]
    tmp_out = raw_dir / f".merge_{slug}.mp4"
    if a_cands:
        args = [
            "-i",
            str(v_src),
            "-i",
            str(a_cands[0]),
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(tmp_out),
        ]
    else:
        args = ["-i", str(v_src), "-c", "copy", "-movflags", "+faststart", str(tmp_out)]

    res = ffmpeg_engine.run_ffmpeg(args)
    if res.returncode != 0 or not tmp_out.is_file() or tmp_out.stat().st_size < 50_000:
        tmp_out.unlink(missing_ok=True)
        # Fallback re-encode in case codec in container isn't copyable (e.g. av1/mp4)
        fb_args = (
            [
                "-i",
                str(v_src),
                "-i",
                str(a_cands[0]),
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "22",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                str(tmp_out),
            ]
            if a_cands
            else [
                "-i",
                str(v_src),
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "22",
                "-movflags",
                "+faststart",
                str(tmp_out),
            ]
        )
        res2 = ffmpeg_engine.run_ffmpeg(fb_args)
        if res2.returncode != 0 or not tmp_out.is_file() or tmp_out.stat().st_size < 50_000:
            tmp_out.unlink(missing_ok=True)
            return False

    tmp_out.replace(target_mp4)
    for leftover in list(raw_dir.glob(f"{slug}.f*.*")):
        if leftover != target_mp4:
            leftover.unlink(missing_ok=True)
    return True


def _load_manifest(manifest_path: Path = MANIFEST_PATH) -> dict[str, dict[str, Any]]:
    if manifest_path.is_file():
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _save_manifest(data: dict[str, dict[str, Any]], manifest_path: Path = MANIFEST_PATH) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _extract_entry_meta(info: Any) -> dict[str, Any]:
    if not isinstance(info, dict):
        return {}
    if isinstance(info.get("entries"), list) and info["entries"]:
        for entry in info["entries"]:
            if isinstance(entry, dict):
                return entry
    return info


def _download_single_target(
    slug: str,
    query_or_url: str,
    *,
    raw_dir: Path,
    ffmpeg_location: str | None,
    is_fallback_search: bool = False,
) -> tuple[bool, dict[str, Any], str]:
    import yt_dlp

    target_mp4 = raw_dir / f"{slug}.mp4"
    outtmpl = str(raw_dir / f"{slug}.%(ext)s")

    ydl_opts: dict[str, Any] = {
        "format": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]/best[ext=mp4]",
        "merge_output_format": "mp4",
        "outtmpl": outtmpl,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "retries": 2,
        "fragment_retries": 2,
        "match_filter": yt_dlp.utils.match_filter_func("duration <= 120 & duration >= 15"),
    }
    if ffmpeg_location:
        ydl_opts["ffmpeg_location"] = ffmpeg_location
    if is_fallback_search:
        ydl_opts["max_downloads"] = 1

    meta: dict[str, Any] = {}
    err_msg = ""
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(query_or_url, download=True)
            entry = _extract_entry_meta(info)
            if entry:
                meta = {
                    "title": str(entry.get("title") or ""),
                    "source_url": str(entry.get("webpage_url") or entry.get("url") or query_or_url),
                    "duration_sec": float(entry.get("duration") or 0.0),
                    "uploader": str(entry.get("uploader") or ""),
                }
    except yt_dlp.utils.MaxDownloadsReached:
        # Expected when fallback ytsearch5 hits its first valid 15-120s match
        pass
    except Exception as exc:
        err_msg = str(exc)

    # Merge any unmerged .fXXX.mp4 + .fXXX.m4a fragments produced by yt-dlp
    if not target_mp4.is_file() or target_mp4.stat().st_size < 50_000:
        _merge_split_downloads(slug, raw_dir=raw_dir)

    # Remux/rename non-mp4 fallback if yt-dlp produced webm/mkv without merging
    if not target_mp4.is_file() or target_mp4.stat().st_size < 50_000:
        for alt in sorted(raw_dir.glob(f"{slug}.*")):
            if alt.suffix.lower() in (".mkv", ".webm", ".mov") and alt.stat().st_size > 50_000:
                res = ffmpeg_engine.run_ffmpeg(
                    [
                        "-i",
                        str(alt),
                        "-c:v",
                        "libx264",
                        "-preset",
                        "veryfast",
                        "-crf",
                        "22",
                        "-c:a",
                        "aac",
                        "-movflags",
                        "+faststart",
                        str(target_mp4),
                    ]
                )
                if (
                    res.returncode == 0
                    and target_mp4.is_file()
                    and target_mp4.stat().st_size > 50_000
                ):
                    alt.unlink(missing_ok=True)
                    break

    ok = target_mp4.is_file() and target_mp4.stat().st_size > 50_000
    return ok, meta, err_msg


def fetch_reference_videos(
    targets: list[tuple[str, str]] | None = None,
    *,
    raw_dir: Path = RAW_DIR,
    urls_file: Path = URLS_FILE,
    force: bool = False,
    limit: int | None = None,
) -> dict[str, Any]:
    """Downloads reference launch spots (15-120s, <=1080p mp4) into references/raw/."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    manifest = _load_manifest(raw_dir / "manifest.json")

    user_targets = load_user_urls(urls_file)
    all_targets = list(targets) if targets is not None else [*user_targets, *DEFAULT_SEARCH_TARGETS]
    if limit is not None and limit > 0:
        all_targets = all_targets[:limit]

    ffmpeg_loc = _ffmpeg_location()
    downloaded: list[dict[str, Any]] = []
    skipped: list[str] = []
    failed: list[dict[str, str]] = []

    for slug, query_or_url in all_targets:
        dest = raw_dir / f"{slug}.mp4"
        if not force and not (dest.is_file() and dest.stat().st_size > 50_000):
            _merge_split_downloads(slug, raw_dir=raw_dir)
        if not force and dest.is_file() and dest.stat().st_size > 50_000:
            probe_dur = 0.0
            try:
                probe_dur = round(ffmpeg_engine.probe_media(dest).duration_ms / 1000.0, 2)
            except Exception:
                pass
            if slug in manifest and manifest[slug].get("source_url"):
                skipped.append(slug)
            else:
                entry = {
                    "slug": slug,
                    "path": str(dest),
                    "size_bytes": dest.stat().st_size,
                    "source_query": query_or_url,
                    "source_url": query_or_url,
                    "title": slug,
                    "duration_sec": probe_dur,
                    "updated_at": time.time(),
                }
                manifest[slug] = entry
                downloaded.append(entry)
            continue

        if force and dest.exists():
            dest.unlink(missing_ok=True)

        ok, meta, err_msg = _download_single_target(
            slug,
            query_or_url,
            raw_dir=raw_dir,
            ffmpeg_location=ffmpeg_loc,
            is_fallback_search=False,
        )
        # If ytsearch1 picked a video rejected by duration <=120 & >=15 filter, widen to ytsearch5
        if not ok and query_or_url.startswith("ytsearch1:"):
            broader = "ytsearch5:" + query_or_url[len("ytsearch1:") :]
            ok, meta2, err2 = _download_single_target(
                slug,
                broader,
                raw_dir=raw_dir,
                ffmpeg_location=ffmpeg_loc,
                is_fallback_search=True,
            )
            if meta2:
                meta = meta2
            if err2 and not err_msg:
                err_msg = err2

        if ok:
            entry = {
                "slug": slug,
                "path": str(dest),
                "size_bytes": dest.stat().st_size,
                "source_query": query_or_url,
                "source_url": meta.get("source_url") or query_or_url,
                "title": meta.get("title") or slug,
                "duration_sec": meta.get("duration_sec") or 0.0,
                "updated_at": time.time(),
            }
            manifest[slug] = entry
            downloaded.append(entry)
        else:
            failed.append(
                {
                    "slug": slug,
                    "query": query_or_url,
                    "error": err_msg or "filtered_out_or_unavailable",
                }
            )

    _save_manifest(manifest, raw_dir / "manifest.json")
    return {
        "raw_dir": str(raw_dir),
        "total_targets": len(all_targets),
        "downloaded_count": len(downloaded),
        "skipped_count": len(skipped),
        "failed_count": len(failed),
        "downloaded": downloaded,
        "skipped": skipped,
        "failed": failed,
        "available_mp4s": sorted(p.name for p in raw_dir.glob("*.mp4")),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Fetch product launch reference videos via yt-dlp."
    )
    parser.add_argument("--force", action="store_true", help="Re-download existing mp4 files.")
    parser.add_argument("--limit", type=int, default=0, help="Limit number of targets to fetch.")
    args = parser.parse_args()
    summary = fetch_reference_videos(force=args.force, limit=args.limit or None)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
