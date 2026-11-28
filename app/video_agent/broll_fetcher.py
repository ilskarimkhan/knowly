"""app/video_agent/broll_fetcher.py - Thin wrapper around asset_hunter for backward compatibility."""

from __future__ import annotations

from pathlib import Path

from app.video_agent.asset_hunter import hunt_broll_asset


async def fetch_broll_clip(
    query: str,
    *,
    broll_dir: Path,
    aspect_ratio: str = "16:9",
) -> str | None:
    """Delegates to asset_hunter.hunt_broll_asset and returns relative media path or None."""
    public_dir = broll_dir.parent if broll_dir.name == "broll" else broll_dir
    res = await hunt_broll_asset(query, public_dir=public_dir, aspect_ratio=aspect_ratio)
    return res["mediaFile"] if res else None
