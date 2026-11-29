"""app/video_agent/asset_manifest.py - Stage-B video-only AssetManifest & pure_3d_motion mode."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.video_agent.audio_vault import VAULT_DIR, sync_audio_to_remotion_public
from app.video_agent.broll_harvester import VAULT_BROLL_DIR, hunt_broll_for_query

BrollMode = Literal["pure_3d_motion", "motion_video_only"]


class ManifestMediaClip(BaseModel):
    query: str
    mediaType: Literal["video", "none"] = "video"
    mediaFile: str
    source: str = "pixabay_video"
    motion_score: float = 0.0


class AssetManifest(BaseModel):
    broll_mode: BrollMode = "motion_video_only"
    audio: dict[str, Any] = Field(default_factory=dict)
    broll_by_query: dict[str, dict[str, str] | None] = Field(default_factory=dict)
    unique_video_files: list[str] = Field(default_factory=list)


async def prepare_asset_manifest(
    queries: list[str],
    *,
    public_dir: Path,
    broll_mode: BrollMode = "motion_video_only",
    aspect_ratio: str = "16:9",
    visual_preset: str = "apple_obsidian",
    visual_world: str | None = None,
    preferred_music_file: str | None = None,
    exclude_music_files: list[str] | None = None,
    visual_world_mood: str = "",
    vault_dir: Path = VAULT_DIR,
    fps: int = 30,
    product_domain: str = "",
    scene_headlines: dict[str, str] | None = None,
) -> AssetManifest:
    """Prepares audio + strictly unique .mp4 B-Roll (or 0 stock B-Roll in pure_3d_motion mode)."""
    audio_info = await sync_audio_to_remotion_public(
        public_dir,
        visual_preset=visual_preset,
        visual_world=visual_world,
        preferred_music_file=preferred_music_file,
        exclude_music_files=exclude_music_files,
        vault_dir=vault_dir,
        fps=fps,
    )

    if broll_mode == "pure_3d_motion":
        return AssetManifest(
            broll_mode="pure_3d_motion",
            audio=audio_info,
            broll_by_query={},
            unique_video_files=[],
        )

    hl_map = scene_headlines or {}
    unique_queries: list[str] = []
    seen_q: set[str] = set()
    for q in queries:
        norm = " ".join(str(q or "").strip().split())
        if norm and norm.lower() not in seen_q:
            seen_q.add(norm.lower())
            unique_queries.append(norm)

    exclude_files: set[str] = set()
    broll_by_query: dict[str, dict[str, str] | None] = {}
    unique_files: list[str] = []

    # Sequential or guarded deduction ensures two different queries never reuse the same clip
    tasks = [
        hunt_broll_for_query(
            q,
            public_dir=public_dir,
            aspect_ratio=aspect_ratio,
            vault_dir=vault_dir,
            exclude_files=exclude_files,
            product_domain=product_domain,
            scene_headline=hl_map.get(q, ""),
            visual_world_mood=visual_world_mood,
            video_only=True,
        )
        for q in unique_queries
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for q, res in zip(unique_queries, results, strict=False):
        if isinstance(res, dict) and res.get("mediaType") == "video":
            mf = str(res.get("mediaFile") or "")
            if mf and mf.lower().endswith(".mp4") and mf not in unique_files:
                broll_by_query[q] = res
                unique_files.append(mf)
                continue
        broll_by_query[q] = None

    return AssetManifest(
        broll_mode="motion_video_only",
        audio=audio_info,
        broll_by_query=broll_by_query,
        unique_video_files=unique_files,
    )


__all__ = [
    "AssetManifest",
    "BrollMode",
    "ManifestMediaClip",
    "VAULT_BROLL_DIR",
    "prepare_asset_manifest",
]
