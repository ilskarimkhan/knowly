"""app/video_agent/asset_hunter.py - Compatibility facade delegating to audio_vault & broll_harvester."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.video_agent.audio_vault import VAULT_DIR, sync_audio_to_remotion_public
from app.video_agent.broll_harvester import hunt_broll_for_query


async def hunt_sfx_catalog(
    sfx_dir: Path,
    *,
    fps: int = 30,
    timeout_sec: float = 12.0,
) -> dict[str, dict[str, Any]]:
    del timeout_sec
    public_dir = sfx_dir.parent if sfx_dir.name == "sfx" else sfx_dir
    synced = await sync_audio_to_remotion_public(public_dir, vault_dir=VAULT_DIR, fps=fps)
    return dict(synced.get("sfx") or {})


async def hunt_music_track(
    music_dir: Path,
    *,
    mood: str = "apple_obsidian",
    timeout_sec: float = 15.0,
) -> Path:
    del timeout_sec
    public_dir = music_dir.parent if music_dir.name == "music" else music_dir
    synced = await sync_audio_to_remotion_public(
        public_dir, visual_preset=mood, vault_dir=VAULT_DIR
    )
    return Path(str(synced["music_path"]))


async def prepare_studio_audio(
    public_dir: Path,
    *,
    visual_preset: str = "apple_obsidian",
    fps: int = 30,
) -> tuple[dict[str, dict[str, Any]], Path]:
    """Synchronizes Freesound studio SFX & music into remotion_studio/public and returns (sfx, music_path)."""
    synced = await sync_audio_to_remotion_public(
        public_dir,
        visual_preset=visual_preset,
        vault_dir=VAULT_DIR,
        fps=fps,
    )
    return dict(synced.get("sfx") or {}), Path(str(synced["music_path"]))


async def hunt_broll_asset(
    query: str,
    *,
    public_dir: Path,
    aspect_ratio: str = "16:9",
    exclude_files: set[str] | None = None,
    product_domain: str = "",
    scene_headline: str = "",
    timeout_sec: float = 12.0,
) -> dict[str, str] | None:
    del timeout_sec
    return await hunt_broll_for_query(
        query,
        public_dir=public_dir,
        aspect_ratio=aspect_ratio,
        vault_dir=VAULT_DIR,
        exclude_files=exclude_files,
        product_domain=product_domain,
        scene_headline=scene_headline,
    )
