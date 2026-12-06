"""app/video_agent/spec_lock.py - Deterministic format lock (LockedVideoSpec)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

LockedAspectRatio = Literal["16:9", "9:16", "1:1"]
LockedCompositionId = Literal[
    "ProductLaunchLandscape",
    "ProductLaunchVertical",
    "ProductLaunchSquare",
]


class LockedVideoSpec(BaseModel):
    aspect_ratio: LockedAspectRatio = "16:9"
    width: int = 1920
    height: int = 1080
    composition_id: LockedCompositionId = "ProductLaunchLandscape"
    fps: int = 30
    reason: str = "default_landscape"


_VERTICAL_RX = re.compile(
    r"(?i)(?:\b9\s*[:xх×/]\s*16\b|\bвертикаль\w*\b|\breels\b|\bрилс\w*\b|"
    r"\bshorts\b|\bшортс\w*\b|\bтикток\w*\b|\btiktok\b|\bсторис\w*\b|\bstories\b|"
    r"\bportrait\b|\bvertical\b)"
)
_SQUARE_RX = re.compile(
    r"(?i)(?:\b1\s*[:xх×/]\s*1\b|\bквадрат\w*\b|\bsquare\b|\bпост\s+в\s+инст\w*\b)"
)
_LANDSCAPE_RX = re.compile(
    r"(?i)(?:\b16\s*[:xх×/]\s*9\b|\bгоризонтал\w*\b|\byoutube\b|\bютуб\w*\b|"
    r"\bлендинг\w*\b|\bсайт\w*\b|\blandscape\b|\bwidescreen\b)"
)


def locked_spec_for_aspect(
    aspect_ratio: str,
    *,
    fps: int = 30,
    reason: str = "explicit",
) -> LockedVideoSpec:
    ar = str(aspect_ratio or "16:9").strip()
    if ar == "9:16":
        return LockedVideoSpec(
            aspect_ratio="9:16",
            width=1080,
            height=1920,
            composition_id="ProductLaunchVertical",
            fps=fps,
            reason=reason,
        )
    if ar == "1:1":
        return LockedVideoSpec(
            aspect_ratio="1:1",
            width=1080,
            height=1080,
            composition_id="ProductLaunchSquare",
            fps=fps,
            reason=reason,
        )
    return LockedVideoSpec(
        aspect_ratio="16:9",
        width=1920,
        height=1080,
        composition_id="ProductLaunchLandscape",
        fps=fps,
        reason=reason,
    )


def parse_locked_video_spec(
    text: str,
    *,
    fallback_aspect: str | None = None,
    fps: int = 30,
) -> LockedVideoSpec:
    """Deterministically lock composition, width, and height BEFORE any LLM call."""
    raw = str(text or "")
    if _VERTICAL_RX.search(raw):
        return locked_spec_for_aspect("9:16", fps=fps, reason="vertical_keyword_match")
    if _SQUARE_RX.search(raw):
        return locked_spec_for_aspect("1:1", fps=fps, reason="square_keyword_match")
    if _LANDSCAPE_RX.search(raw):
        return locked_spec_for_aspect("16:9", fps=fps, reason="landscape_keyword_match")
    if fallback_aspect in {"16:9", "9:16", "1:1"}:
        return locked_spec_for_aspect(
            str(fallback_aspect),
            fps=fps,
            reason="existing_session_lock",
        )
    return locked_spec_for_aspect("16:9", fps=fps, reason="default_landscape")


def composition_id_for_spec(width: int, height: int, aspect_ratio: str = "") -> LockedCompositionId:
    ar = str(aspect_ratio or "").strip()
    if ar == "9:16" or (width == 1080 and height == 1920):
        return "ProductLaunchVertical"
    if ar == "1:1" or (width == 1080 and height == 1080):
        return "ProductLaunchSquare"
    return "ProductLaunchLandscape"


def assert_props_match_locked_spec(
    props_or_path: dict[str, Any] | Path | str,
    locked_spec: LockedVideoSpec,
    *,
    composition_id: str | None = None,
) -> None:
    """Hard guard executed immediately before `npx remotion render`."""
    if isinstance(props_or_path, (Path, str)):
        data = json.loads(Path(props_or_path).read_text(encoding="utf-8"))
    else:
        data = dict(props_or_path)

    w = int(data.get("width") or 0)
    h = int(data.get("height") or 0)
    ar = str(data.get("aspectRatio") or "")
    actual_comp = str(composition_id or composition_id_for_spec(w, h, ar))

    if w != locked_spec.width or h != locked_spec.height or ar != locked_spec.aspect_ratio:
        raise AssertionError(
            f"LockedVideoSpec dimension mismatch: props=({w}x{h}, {ar}) != locked=({locked_spec.width}x{locked_spec.height}, {locked_spec.aspect_ratio})"
        )
    if actual_comp != locked_spec.composition_id:
        raise AssertionError(
            f"LockedVideoSpec composition mismatch: {actual_comp} != {locked_spec.composition_id}"
        )
