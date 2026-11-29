"""app/video_agent/preproduction.py - 2-stage Preproduction (Storyboard + StyleLock + Strict Validators)."""

from __future__ import annotations

import logging
import math
import re
from typing import Literal

from pydantic import BaseModel, Field

from app.video_agent.schemas import (
    _DANGLING_PREPOSITIONS,
    _RU_ENGLISH_LEAKS,
    AI_SLOP_STOPWORDS,
    VideoTimelineSpec,
    audit_spec_anti_slop,
    is_grammatically_complete_phrase,
    tighten_headline,
)

_log = logging.getLogger("knowly.video_agent.preproduction")

STORYBOARD_PROMPT = """Ты режиссёр-постановщик launch-роликов уровня Linear, Raycast и Apple.
Построй цельную 5–6 актовую историю о продукте с единым Style Lock от первого до последнего кадра:
1. Hook (1 крупная мысль, 2–5 слов, тёмный 3D WebGL фон);
2. Contrast / Context (1 чёткий контраст «рутина -> скорость» на контрастной светлой или тёмной плоскости);
3. Continuous3DUiWorld (непрерывный 7–9с 3D-полёт камеры: вход macOS-окна -> фокус-пулл на ввод -> 100% допечатывание промпта -> клик -> код/результат);
4. Proof Beats (2–3 коротких факта результата без канцелярита и ИИ-клише);
5. Finale BrandLockup (чистое имя бренда и ясный CTA).

ЖЁСТКИЕ ПРАВИЛА:
- 0 декоративных микро-лейблов (< 28px), 0 счётчиков в углу, 0 английских затычек в русском видео.
- Ни одна фраза не заканчивается на предлог или союз («перед», «в», «на», «для», «с», «и»).
- Никаких сырых \\n в коде и никакого ИИ-слопа («Код живёт в темноте», «Клавиши летят» и т.п.).
"""


class StyleLock(BaseModel):
    visual_world: str = "obsidian_cinema"
    dark_bg_hex: str = "#050507"
    light_bg_hex: str = "#F4F5F7"
    accent_hex: str = "#3B82F6"
    text_accent_hex: str = "#60A5FA"
    font_pair_id: str = "apple_precision"


class StoryboardAct(BaseModel):
    act_index: int
    role: Literal["hook", "contrast", "hero_3d_ui", "proof", "broll", "finale"]
    headline: str
    subline: str = ""
    surface_mode: Literal["dark", "light", "accent", "media"] = "dark"
    estimated_words: int = 4


class StoryboardPlan(BaseModel):
    style_lock: StyleLock
    acts: list[StoryboardAct] = Field(default_factory=list)


_WORLD_PALETTES: dict[str, dict[str, str]] = {
    "obsidian_cinema": {
        "dark": "#050507",
        "light": "#F4F5F7",
        "accent": "#3B82F6",
        "accent_sec": "#1D4ED8",
    },
    "swiss_editorial": {
        "dark": "#121212",
        "light": "#F6F4EF",
        "accent": "#C85A2B",
        "accent_sec": "#8F3E1E",
    },
    "kinetic_bold": {
        "dark": "#09090B",
        "light": "#FFFFFF",
        "accent": "#E11D48",
        "accent_sec": "#9F1239",
    },
    "clean_studio_light": {
        "dark": "#0F172A",
        "light": "#FFFFFF",
        "accent": "#0F766E",
        "accent_sec": "#115E59",
    },
    "precision_mono": {
        "dark": "#0A0E17",
        "light": "#F1F5F9",
        "accent": "#10B981",
        "accent_sec": "#047857",
    },
}

_SAFE_RU_WORD_SUBS: dict[str, str] = {
    "PULSE": "ИМПУЛЬС",
    "SYNC": "СИНХРОН",
    "FLOW": "ПОТОК",
    "AUTO": "АВТО",
    "DOCS": "ДОКУМЕНТЫ",
    "DATA": "ДАННЫЕ",
    "WORKFLOW": "ПРОЦЕСС",
    "STUDIO": "СТУДИЯ",
}


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    clean = str(hex_color or "").strip().lstrip("#")
    if len(clean) == 3:
        clean = "".join(ch * 2 for ch in clean)
    if len(clean) != 6:
        return 255, 255, 255
    try:
        return int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16)
    except ValueError:
        return 255, 255, 255


def _relative_luminance(hex_color: str) -> float:
    r, g, b = _hex_to_rgb(hex_color)
    channels: list[float] = []
    for v in (r, g, b):
        s = v / 255.0
        channels.append(s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    """Computes WCAG 2.1 contrast ratio between foreground and background hex colors."""
    l1 = _relative_luminance(fg_hex)
    l2 = _relative_luminance(bg_hex)
    hi = max(l1, l2)
    lo = min(l1, l2)
    return round((hi + 0.05) / (lo + 0.05), 2)


def ensure_wcag_text_hex(fg_hex: str, bg_hex: str, min_ratio: float = 4.5) -> str:
    """Adjusts foreground accent toward white or dark ink until WCAG >= min_ratio holds."""
    if contrast_ratio(fg_hex, bg_hex) >= min_ratio:
        return fg_hex.upper() if fg_hex.startswith("#") else f"#{fg_hex.upper()}"
    bg_lum = _relative_luminance(bg_hex)
    target = (255, 255, 255) if bg_lum < 0.35 else (14, 16, 20)
    r0, g0, b0 = _hex_to_rgb(fg_hex)
    for step in range(1, 25):
        t = step / 24.0
        r = int(round(r0 + (target[0] - r0) * t))
        g = int(round(g0 + (target[1] - g0) * t))
        b = int(round(b0 + (target[2] - b0) * t))
        cand = f"#{r:02X}{g:02X}{b:02X}"
        if contrast_ratio(cand, bg_hex) >= min_ratio:
            return cand
    return "#FFFFFF" if bg_lum < 0.35 else "#0E1014"


def count_visible_words(text: str) -> int:
    return len([w for w in str(text or "").strip().split() if w])


def reading_time_min_frames(
    word_count: int,
    *,
    fps: int = 30,
    beat_aligned_min_sec: float = 1.6,
    is_staccato: bool = False,
) -> int:
    """Enforces min_duration_sec = max(beat_aligned_min, (word_count / 2.6) + 0.75)."""
    if is_staccato:
        sec = max(1.35, min(1.85, max(1, word_count) * 0.50))
        return int(math.ceil(sec * fps))
    sec = max(beat_aligned_min_sec, (max(1, word_count) / 2.6) + 0.75)
    return int(math.ceil(sec * fps))


def _scrub_english_leaks(text: str, *, product_name: str, is_ru: bool) -> str:
    if not text or not is_ru:
        return text
    out = str(text)
    prod_tokens = {tok.lower() for tok in product_name.split() if tok}
    for en_tok, ru_sub in _SAFE_RU_WORD_SUBS.items():
        if en_tok.lower() in prod_tokens:
            continue
        out = re.sub(rf"\b{re.escape(en_tok)}\b", ru_sub, out, flags=re.IGNORECASE)
    for leak in _RU_ENGLISH_LEAKS:
        if leak.lower() in prod_tokens:
            continue
        if leak.lower() in out.lower():
            out = re.sub(re.escape(leak), "", out, flags=re.IGNORECASE).strip(" /·-—")
    return " ".join(out.split())


def _fix_slop_and_dangling(text: str, fallback: str = "") -> str:
    clean = str(text or "").strip()
    if not clean:
        return fallback
    low = clean.lower()
    for stop in AI_SLOP_STOPWORDS:
        if stop in low:
            return fallback or clean
    if not is_grammatically_complete_phrase(clean):
        fixed = tighten_headline(clean, max_words=5)
        return fixed or fallback
    return clean


def _expand_literal_newlines(code_lines: list[str]) -> list[str]:
    expanded: list[str] = []
    for raw_ln in code_lines:
        normalized = (
            str(raw_ln or "").replace("\\r\\n", "\n").replace("\\n", "\n").replace("\r\n", "\n")
        )
        for part in normalized.split("\n"):
            stripped = part.rstrip()
            if stripped:
                expanded.append(stripped)
    return expanded


def _trim_prompt_for_typing(prompt: str, max_chars: int = 44) -> str:
    clean = " ".join(str(prompt or "").replace("\\n", " ").split()).strip()
    if len(clean) > max_chars:
        clean = clean[:max_chars].rsplit(" ", 1)[0].strip(" ,;:-") or clean[:max_chars]
    words = clean.split()
    while len(words) > 2 and words[-1].lower().strip(".,!?:;—-«»\"'") in _DANGLING_PREPOSITIONS:
        words.pop()
    return " ".join(words).strip(" ,;:-") or clean


def _has_static_image_ext(path_str: str | None) -> bool:
    if not path_str:
        return False
    return (
        str(path_str).lower().strip().endswith((".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"))
    )


def build_style_lock(spec: VideoTimelineSpec) -> StyleLock:
    palette = _WORLD_PALETTES.get(spec.visualWorld) or _WORLD_PALETTES["obsidian_cinema"]
    text_acc = ensure_wcag_text_hex(palette["accent"], palette["dark"], min_ratio=4.5)
    return StyleLock(
        visual_world=spec.visualWorld,
        dark_bg_hex=palette["dark"],
        light_bg_hex=palette["light"],
        accent_hex=palette["accent"],
        text_accent_hex=text_acc,
        font_pair_id=spec.fontPairId,
    )


def validate_and_enforce_preproduction(
    spec: VideoTimelineSpec,
    *,
    video_only_broll: bool = True,
) -> tuple[VideoTimelineSpec, list[str]]:
    """Enforces Reading Budget, 0 microtext <28px, 0 \\n, 0 photo B-Roll, WCAG>=4.5, 100% typing."""
    warnings: list[str] = []
    fps = max(24, int(spec.fps or 30))
    is_ru = (spec.language or "ru").lower().startswith("ru")
    prod = (spec.productName or "Продукт").strip()

    style_lock = build_style_lock(spec)
    spec.textAccentHex = style_lock.text_accent_hex
    if spec.fontPairId == "bold_launch" and spec.displayFontFamily == "Unbounded":
        spec.displayFontFamily = "Manrope"
        spec.bodyFontFamily = "Inter"
        spec.accentFontFamily = "Manrope"

    palette = _WORLD_PALETTES.get(spec.visualWorld) or _WORLD_PALETTES["obsidian_cinema"]
    seen_headlines: set[str] = set()
    seen_media: set[str] = set()

    for idx, sc in enumerate(spec.scenes):
        # 1. Strip decorative < 28px microtext labels (04 / АРХИТЕКТУРА, eyebrows, tiny UI corners)
        sc.eyebrow = ""
        sc.markerLabel = ""

        # 2. Clean headlines, accents, sublines from English leaks, AI-slop, dangling words
        sc.headline = _scrub_english_leaks(sc.headline, product_name=prod, is_ru=is_ru)
        sc.headline = _fix_slop_and_dangling(sc.headline, fallback=f"{prod} работает быстрее")
        if sc.subline:
            sc.subline = _scrub_english_leaks(sc.subline, product_name=prod, is_ru=is_ru)
            sc.subline = _fix_slop_and_dangling(sc.subline, fallback="")
            if sc.subline and len(sc.subline.split()) > 7:
                sc.subline = tighten_headline(sc.subline, max_words=7)
        if sc.accentWord:
            sc.accentWord = _scrub_english_leaks(sc.accentWord, product_name=prod, is_ru=is_ru)
            if sc.accentWord and sc.accentWord.lower() not in sc.headline.lower():
                words = [w.strip(".,!?:;") for w in sc.headline.split() if len(w) >= 3]
                sc.accentWord = words[-1] if words else ""

        # Deduplicate scene headlines across story (keep BrandLockup product name exact)
        if sc.type != "BrandLockupScene" and sc.headline:
            norm_hl = sc.headline.lower().strip()
            if norm_hl in seen_headlines:
                alt = _fix_slop_and_dangling(sc.subline or f"{prod} без задержек")
                if alt and alt.lower().strip() not in seen_headlines:
                    sc.headline = tighten_headline(alt, max_words=5)
                elif idx == 1:
                    sc.headline = f"{prod} без рутины"
                else:
                    sc.headline = tighten_headline(f"Точный результат {prod}", max_words=5)
            seen_headlines.add(sc.headline.lower().strip())

        # Clean RapidBeats + StaccatoWords + ContrastSplit
        if sc.rapidBeats:
            cleaned_beats = []
            for b_i, rb in enumerate(sc.rapidBeats):
                b_txt = _scrub_english_leaks(rb.text, product_name=prod, is_ru=is_ru)
                b_txt = _fix_slop_and_dangling(b_txt, fallback=f"Шаг {b_i + 1} без задержек")
                rb.text = tighten_headline(b_txt, max_words=5)
                if not is_grammatically_complete_phrase(rb.text):
                    rb.text = tighten_headline(rb.text, max_words=4)
                rb.accentWord = _scrub_english_leaks(rb.accentWord, product_name=prod, is_ru=is_ru)
                cleaned_beats.append(rb)
            sc.rapidBeats = cleaned_beats

        if sc.staccatoWords:
            ru_fallbacks = ["КОД", "ТОЧНОСТЬ", "РЕЛИЗ"]
            fixed_sw: list[str] = []
            for w_i, sw in enumerate(sc.staccatoWords):
                w_clean = _scrub_english_leaks(sw, product_name=prod, is_ru=is_ru).strip()
                if is_ru and not re.search(r"[А-Яа-яЁё]", w_clean):
                    w_clean = ru_fallbacks[w_i % len(ru_fallbacks)]
                fixed_sw.append(w_clean.upper()[:12])
            sc.staccatoWords = fixed_sw[:3]

        sc.beforeLabel = (
            _scrub_english_leaks(sc.beforeLabel, product_name=prod, is_ru=is_ru) or "До"
        )
        sc.afterLabel = (
            _scrub_english_leaks(sc.afterLabel, product_name=prod, is_ru=is_ru) or f"С {prod}"
        )
        sc.beforeLines = [
            _fix_slop_and_dangling(_scrub_english_leaks(ln, product_name=prod, is_ru=is_ru), ln)
            for ln in sc.beforeLines
        ]
        sc.afterLines = [
            _fix_slop_and_dangling(_scrub_english_leaks(ln, product_name=prod, is_ru=is_ru), ln)
            for ln in sc.afterLines
        ]
        sc.ctaText = _scrub_english_leaks(sc.ctaText, product_name=prod, is_ru=is_ru)
        sc.ctaSubtext = _scrub_english_leaks(sc.ctaSubtext, product_name=prod, is_ru=is_ru)

        # 3. Expand literal \n in uiCodeLines + enforce 100% prompt typing before click
        if sc.uiCodeLines:
            sc.uiCodeLines = _expand_literal_newlines(sc.uiCodeLines)
        if sc.uiPrompt:
            sc.uiPrompt = _trim_prompt_for_typing(sc.uiPrompt, max_chars=44)
        sc.uiWorkspaceLabel = _scrub_english_leaks(
            sc.uiWorkspaceLabel, product_name=prod, is_ru=is_ru
        )
        sc.uiActionLabel = _scrub_english_leaks(sc.uiActionLabel, product_name=prod, is_ru=is_ru)
        sc.uiOutputTitle = _scrub_english_leaks(sc.uiOutputTitle, product_name=prod, is_ru=is_ru)

        # 4. Zero static photos & zero duplicate footage in B-Roll slots
        if video_only_broll:
            if sc.mediaType == "image" or _has_static_image_ext(sc.mediaFile):
                warnings.append(f"Removed static image B-Roll from {sc.id}: {sc.mediaFile}")
                sc.mediaType = "none"
                sc.mediaFile = None
                if sc.surfaceMode == "media":
                    sc.surfaceMode = "dark"
            if sc.mediaFile:
                norm_mf = str(sc.mediaFile).strip().lower()
                if norm_mf in seen_media:
                    warnings.append(f"Removed duplicate B-Roll {sc.mediaFile} from {sc.id}")
                    sc.mediaType = "none"
                    sc.mediaFile = None
                else:
                    seen_media.add(norm_mf)
            if sc.montageClips:
                unique_clips = []
                for mc in sc.montageClips:
                    if mc.mediaType == "image" or _has_static_image_ext(mc.mediaFile):
                        continue
                    if mc.mediaFile:
                        nm = str(mc.mediaFile).strip().lower()
                        if nm in seen_media:
                            continue
                        seen_media.add(nm)
                    if is_ru and mc.caption:
                        mc.caption = _scrub_english_leaks(
                            mc.caption, product_name=prod, is_ru=is_ru
                        )
                    unique_clips.append(mc)
                sc.montageClips = unique_clips

        # 5. Enforce Reading Time Budget on every scene + UI typing-before-click timing
        if sc.type == "staccato_stutter":
            n_words = max(3, len(sc.staccatoWords))
            min_f = reading_time_min_frames(n_words, fps=fps, is_staccato=True)
            sc.durationInFrames = max(min_f, min(int(1.85 * fps), sc.durationInFrames))
        elif sc.type in ("Continuous3DUiWorld", "UiMorphStageScene", "wireframe_split_ui"):
            is_continuous = sc.type == "Continuous3DUiWorld"
            min_ui = int((7.0 if is_continuous else 4.2) * fps)
            word_cnt = count_visible_words(sc.headline) + count_visible_words(sc.uiPrompt)
            budget_f = reading_time_min_frames(
                word_cnt, fps=fps, beat_aligned_min_sec=7.0 if is_continuous else 4.2
            )
            sc.durationInFrames = max(min_ui, budget_f, sc.durationInFrames)
            # Compute deterministic typing end & cursor click strictly before Phase 3
            phase2_start = 32 if is_continuous else 14
            prompt_chars = max(12, len(sc.uiPrompt))
            typing_end = min(
                int(sc.durationInFrames * 0.42), phase2_start + max(30, int(prompt_chars * 1.15))
            )
            click_f = max(typing_end + 8, int(sc.durationInFrames * 0.48))
            click_f = min(click_f, int(sc.durationInFrames * 0.56))
            sc.typingEndFrameOffset = min(typing_end, click_f - 6)
            sc.clickFrameOffset = click_f
        else:
            word_cnt = (
                count_visible_words(sc.headline)
                + count_visible_words(sc.subline)
                + sum(count_visible_words(rb.text) for rb in sc.rapidBeats)
                + sum(count_visible_words(ln) for ln in sc.afterLines[:3])
            )
            beat_min_s = 2.6 if sc.type == "BrandLockupScene" else 1.7
            budget_f = reading_time_min_frames(word_cnt, fps=fps, beat_aligned_min_sec=beat_min_s)
            if sc.durationInFrames < budget_f:
                sc.durationInFrames = budget_f

        # 6. Verify WCAG >= 4.5:1 foreground contrast on dark/light/accent surfaces (matches presets.ts)
        accent_bg = (
            palette["accent"]
            if contrast_ratio("#FFFFFF", palette["accent"]) >= 4.5
            else palette["accent_sec"]
        )
        bg_hex = (
            palette["light"]
            if sc.surfaceMode == "light"
            else (accent_bg if sc.surfaceMode == "accent" else palette["dark"])
        )
        fg_hex = "#121212" if sc.surfaceMode == "light" else "#FAFAFA"
        if contrast_ratio(fg_hex, bg_hex) < 4.5:
            warnings.append(f"Low text/bg contrast on {sc.id} ({fg_hex} on {bg_hex})")

    extra_issues = audit_spec_anti_slop(spec)
    warnings.extend(extra_issues)
    return spec, warnings
