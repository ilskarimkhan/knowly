"""app/video_agent/media_harvester.py - Parallel coordinator syncing studio audio & B-Roll from assets_vault."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from app.video_agent.audio_vault import VAULT_DIR, sync_audio_to_remotion_public
from app.video_agent.broll_harvester import hunt_broll_for_query


async def harvest_media_bundle(
    queries: list[str],
    *,
    public_dir: Path,
    aspect_ratio: str = "16:9",
    visual_preset: str = "apple_obsidian",
    vault_dir: Path = VAULT_DIR,
    fps: int = 30,
    product_domain: str = "",
    scene_headlines: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Synchronizes studio SFX + music and fetches/caches B-Roll assets concurrently."""
    unique_queries = []
    seen = set()
    for q in queries:
        norm = " ".join(str(q or "").strip().split())
        if norm and norm.lower() not in seen:
            seen.add(norm.lower())
            unique_queries.append(norm)

    hl_map = scene_headlines or {}
    audio_task = sync_audio_to_remotion_public(
        public_dir,
        visual_preset=visual_preset,
        vault_dir=vault_dir,
        fps=fps,
    )
    broll_tasks = [
        hunt_broll_for_query(
            q,
            public_dir=public_dir,
            aspect_ratio=aspect_ratio,
            vault_dir=vault_dir,
            product_domain=product_domain,
            scene_headline=hl_map.get(q, ""),
        )
        for q in unique_queries
    ]

    results = await asyncio.gather(audio_task, *broll_tasks, return_exceptions=True)
    audio_info = results[0] if not isinstance(results[0], Exception) else {}
    broll_by_query: dict[str, dict[str, str] | None] = {}
    for q, res in zip(unique_queries, results[1:], strict=False):
        broll_by_query[q] = None if isinstance(res, Exception) else res

    return {
        "audio": audio_info,
        "broll": broll_by_query,
    }
