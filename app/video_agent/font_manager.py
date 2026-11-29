"""app/video_agent/font_manager.py - Dynamic Cyrillic-safe Google Font pairs & local woff2 downloader."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import httpx

from app.video_agent.schemas import CreativeBrief, FontFaceSpec, FontPairId

_log = logging.getLogger("knowly.video_agent.font_manager")

_CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

FONT_PAIRS: dict[FontPairId, dict[str, str]] = {
    "editorial_luxury": {
        "label": "Editorial Luxury (Cormorant Garamond Italic + Golos Text)",
        "display_family": "Golos Text",
        "body_family": "Golos Text",
        "accent_family": "Cormorant Garamond",
        "mono_family": "JetBrains Mono",
        "css2_query": (
            "family=Cormorant+Garamond:ital,wght@0,500;0,600;1,500;1,600"
            "&family=Golos+Text:wght@400;500;600;700;800"
            "&family=JetBrains+Mono:wght@400;500&display=swap"
        ),
    },
    "apple_precision": {
        "label": "Apple Precision (Onest + Inter)",
        "display_family": "Onest",
        "body_family": "Inter",
        "accent_family": "Cormorant Garamond",
        "mono_family": "JetBrains Mono",
        "css2_query": (
            "family=Onest:wght@500;700;800"
            "&family=Inter:wght@400;500;600;700"
            "&family=Cormorant+Garamond:ital,wght@1,600"
            "&family=JetBrains+Mono:wght@400;500&display=swap"
        ),
    },
    "bold_launch": {
        "label": "Bold Launch (Unbounded + Manrope)",
        "display_family": "Unbounded",
        "body_family": "Manrope",
        "accent_family": "Cormorant Garamond",
        "mono_family": "JetBrains Mono",
        "css2_query": (
            "family=Unbounded:wght@500;700"
            "&family=Manrope:wght@400;500;600;700"
            "&family=Cormorant+Garamond:ital,wght@1,600"
            "&family=JetBrains+Mono:wght@400;500&display=swap"
        ),
    },
    "dev_minimal": {
        "label": "Dev Minimal (IBM Plex Sans + JetBrains Mono)",
        "display_family": "IBM Plex Sans",
        "body_family": "IBM Plex Sans",
        "accent_family": "Cormorant Garamond",
        "mono_family": "JetBrains Mono",
        "css2_query": (
            "family=IBM+Plex+Sans:wght@400;500;600;700"
            "&family=Cormorant+Garamond:ital,wght@1,600"
            "&family=JetBrains+Mono:wght@400;500;600&display=swap"
        ),
    },
    "magazine_contrast": {
        "label": "Magazine Contrast (Playfair Display Italic + Wix Madefor Display)",
        "display_family": "Wix Madefor Display",
        "body_family": "Wix Madefor Display",
        "accent_family": "Playfair Display",
        "mono_family": "JetBrains Mono",
        "css2_query": (
            "family=Playfair+Display:ital,wght@0,600;1,600;1,700"
            "&family=Wix+Madefor+Display:wght@400;500;600;700"
            "&family=JetBrains+Mono:wght@400;500&display=swap"
        ),
    },
    "nordic_clean": {
        "label": "Nordic Clean (Manrope + Cormorant Garamond)",
        "display_family": "Manrope",
        "body_family": "Manrope",
        "accent_family": "Cormorant Garamond",
        "mono_family": "JetBrains Mono",
        "css2_query": (
            "family=Manrope:wght@400;600;700;800"
            "&family=Cormorant+Garamond:ital,wght@1,600"
            "&family=JetBrains+Mono:wght@400;500&display=swap"
        ),
    },
    "studio_clean": {
        "label": "Studio Clean (Wix Madefor Display + Inter)",
        "display_family": "Wix Madefor Display",
        "body_family": "Inter",
        "accent_family": "Wix Madefor Display",
        "mono_family": "JetBrains Mono",
        "css2_query": (
            "family=Wix+Madefor+Display:wght@500;600;700;800"
            "&family=Inter:wght@400;500;600;700"
            "&family=JetBrains+Mono:wght@400;500&display=swap"
        ),
    },
}

FONT_PAIRS["anthropic_editorial"] = dict(FONT_PAIRS["editorial_luxury"])
FONT_PAIRS["bold_tech"] = dict(FONT_PAIRS["bold_launch"])
FONT_PAIRS["linear_dev"] = dict(FONT_PAIRS["dev_minimal"])
FONT_PAIRS["luxury_contrast"] = dict(FONT_PAIRS["magazine_contrast"])


def select_font_pair(brief: CreativeBrief) -> FontPairId:
    """Dynamically chooses one of 6 verified Cyrillic+Latin font pairs based on preset & product."""
    if brief.font_pair and brief.font_pair in FONT_PAIRS:
        return brief.font_pair
    preset = brief.visual_preset
    text_low = f"{brief.product_name} {brief.one_line_pitch}".lower()
    if preset == "anthropic_editorial":
        return "editorial_luxury"
    if preset == "linear_monochrome":
        return "dev_minimal"
    if preset == "google_clean":
        return (
            "magazine_contrast"
            if any(k in text_low for k in ("дизайн", "журнал", "контент", "текст"))
            else "bold_launch"
        )
    # apple_obsidian: choose between editorial_luxury (human/knowledge tools) or apple_precision
    if any(k in text_low for k in ("human", "знани", "личн", "ассистент", "мысл", "иде")):
        return "editorial_luxury"
    return "apple_precision"


_FONT_FACE_RX = re.compile(
    r"/\*\s*(?P<subset>[^*]*?)\s*\*/\s*@font-face\s*\{(?P<body>[^}]+)\}",
    re.DOTALL | re.IGNORECASE,
)


async def ensure_font_pair_local(
    pair_id: FontPairId,
    fonts_dir: Path,
) -> tuple[dict[str, str], list[FontFaceSpec]]:
    """Downloads Cyrillic+Latin Google Font woff2 files locally into public/fonts/<pair_id>/."""
    pair_cfg = FONT_PAIRS.get(pair_id) or FONT_PAIRS["editorial_luxury"]
    pair_dir = fonts_dir / pair_id
    pair_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = pair_dir / "manifest.json"
    css_out = fonts_dir / "fonts.css"

    families = {
        "display_family": pair_cfg["display_family"],
        "body_family": pair_cfg["body_family"],
        "accent_family": pair_cfg["accent_family"],
        "mono_family": pair_cfg["mono_family"],
    }

    # Check warm local cache first
    if manifest_path.is_file():
        try:
            import json

            cached = json.loads(manifest_path.read_text(encoding="utf-8"))
            specs = [FontFaceSpec.model_validate(item) for item in cached]
            if specs and all((fonts_dir.parent / s.file).is_file() for s in specs):
                _write_fonts_css(specs, css_out)
                return families, specs
        except Exception:
            pass

    url = f"https://fonts.googleapis.com/css2?{pair_cfg['css2_query']}"
    specs: list[FontFaceSpec] = []
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(18.0, connect=6.0),
            headers={"User-Agent": _CHROME_UA},
            follow_redirects=True,
        ) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            css_text = resp.text

            idx_counter = 0
            for m in _FONT_FACE_RX.finditer(css_text):
                subset = m.group("subset").strip().lower()
                if subset not in ("cyrillic", "cyrillic-ext", "latin", "latin-ext"):
                    continue
                body = m.group("body")
                m_fam = re.search(r"font-family:\s*['\"]([^'\"]+)['\"]", body)
                m_style = re.search(r"font-style:\s*(\w+)", body)
                m_weight = re.search(r"font-weight:\s*(\d+)", body)
                m_url = re.search(r"src:\s*url\((https://[^)]+\.woff2)\)", body)
                m_range = re.search(r"unicode-range:\s*([^;]+);", body)
                if not (m_fam and m_url):
                    continue

                fam = m_fam.group(1).strip()
                style = "italic" if (m_style and m_style.group(1).lower() == "italic") else "normal"
                weight = int(m_weight.group(1)) if m_weight else 400
                font_url = m_url.group(1).strip()
                u_range = m_range.group(1).strip() if m_range else ""

                slug = re.sub(r"[^a-z0-9]+", "_", fam.lower()).strip("_")
                fname = f"{slug}_{weight}_{style}_{subset}_{idx_counter}.woff2"
                idx_counter += 1
                target_file = pair_dir / fname
                if not target_file.is_file() or target_file.stat().st_size < 1000:
                    f_resp = await client.get(font_url)
                    f_resp.raise_for_status()
                    target_file.write_bytes(f_resp.content)

                specs.append(
                    FontFaceSpec(
                        family=fam,
                        weight=weight,
                        style=style,  # type: ignore[arg-type]
                        file=f"fonts/{pair_id}/{fname}",
                        unicodeRange=u_range,
                    )
                )

        if specs:
            import json

            manifest_path.write_text(
                json.dumps([s.model_dump() for s in specs], ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            _write_fonts_css(specs, css_out)
    except Exception as exc:
        _log.warning(
            "Google Fonts local download skipped (%s), using bundled fallback: %s", pair_id, exc
        )
        return families, []

    return families, specs


def _write_fonts_css(specs: list[FontFaceSpec], css_path: Path) -> None:
    lines: list[str] = []
    for s in specs:
        rel = "../" + s.file.removeprefix("fonts/") if s.file.startswith("fonts/") else s.file
        lines.append("@font-face {")
        lines.append(f"  font-family: '{s.family}';")
        lines.append(f"  font-style: {s.style};")
        lines.append(f"  font-weight: {s.weight};")
        lines.append("  font-display: block;")
        lines.append(f"  src: url('{rel}') format('woff2');")
        if s.unicodeRange:
            lines.append(f"  unicode-range: {s.unicodeRange};")
        lines.append("}")
    css_path.write_text("\n".join(lines), encoding="utf-8")
