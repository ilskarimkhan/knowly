"""app/video_agent/director.py - Converts approved CreativeBrief/Plan into VideoTimelineSpec."""

from __future__ import annotations

import logging
import os
import re
from typing import Any

from dotenv import load_dotenv

from app.video_agent.audio_engine import snap_timeline_to_beats
from app.video_agent.schemas import (
    BeatMapSpec,
    BentoItemSpec,
    CreativeBrief,
    CreativePlan,
    TimelineSceneSpec,
    VideoTimelineSpec,
    tighten_headline,
    validate_no_cliches_and_word_limits,
)

load_dotenv()

_log = logging.getLogger("knowly.video_agent.director")

DIRECTOR_SYSTEM_PROMPT = """Ты креативный директор Apple/Anthropic/Google/Linear Product Launch видео.
Собери строго структурированный JSON `VideoTimelineSpec` из 6–7 сцен на русском/английском согласно брифу.

ЖЁСТКИЕ ПРАВИЛА ПРОДАКШНА:
1. НИКАКОГО typewriter-эффекта на обычных заголовках (typing разрешён ТОЛЬКО в UiMorphStageScene.uiPrompt).
2. НИКАКИХ выдуманных метрик. Если verified_metrics пустой — не выдумывай статистику; при использовании MetricProofScene ставь `metricIsDemo=true`.
3. Максимум 5–7 слов в `headline` и ровно 1 визуальный фокус на экране.
4. Первая сцена ОБЯЗАТЕЛЬНО `KineticHookScene` (мгновенный удар с кадра 0, `accentWord` из `headline`).
5. Финальная сцена ОБЯЗАТЕЛЬНО `BrandLockupScene` (`durationInFrames >= 90` при 30fps).
6. Сцены чередуй по ритму, не делай однообразный слайд-текст: обязательно включи `UiMorphStageScene` (с реальным промптом пользователя и результатом) и `BentoFeatureGridScene`.
"""


def _pick_accent_word(headline: str, fallback: str = "") -> str:
    words = [w.strip(".,!?:;«»\"'") for w in headline.split() if w.strip(".,!?:;«»\"'")]
    if not words:
        return fallback
    long_words = [w for w in words if len(w) >= 4]
    return long_words[-1] if long_words else words[-1]


def _build_deterministic_timeline(
    brief: CreativeBrief,
    plan: CreativePlan,
    broll_map: dict[str, str | None],
    *,
    job_id: str,
    music_file: str,
    voiceover_file: str | None = None,
    fps: int = 30,
) -> VideoTimelineSpec:
    width, height = (1920, 1080) if brief.aspect_ratio == "16:9" else (1080, 1920)
    prod = brief.product_name or "Knowly"
    raw_pitch = (brief.one_line_pitch or "Парсит домашки и собирает учебные конспекты").strip()
    pitch = raw_pitch[:1].upper() + raw_pitch[1:] if raw_pitch else raw_pitch

    def _cap(text: str) -> str:
        t = text.strip()
        return (t[:1].upper() + t[1:]) if t else t

    feat1 = _cap(
        brief.key_features[0] if len(brief.key_features) >= 1 else "Разбор домашних заданий"
    )
    feat2 = _cap(brief.key_features[1] if len(brief.key_features) >= 2 else "Структурные конспекты")
    feat3 = _cap(
        brief.key_features[2] if len(brief.key_features) >= 3 else "Графики и наглядные схемы"
    )

    hook_head = (
        plan.scenes[0].headline if plan.scenes else tighten_headline(f"Учёба с {prod} быстрее", 6)
    )
    if brief.user_notes:
        for n in brief.user_notes:
            if n.startswith("scene_1_headline="):
                hook_head = tighten_headline(n.split("=", 1)[1], 7)

    broll_query = "dark minimal desk laptop typing studio lighting"
    broll_file = broll_map.get(broll_query)

    ui_prompt = f"{prod}: {tighten_headline(feat1, 3)} + конспект с графиками"
    ui_bullets = [
        feat1[:46],
        feat2[:46],
        feat3[:46],
    ]

    dur_scale = brief.duration_sec / 30.0
    scenes: list[TimelineSceneSpec] = [
        TimelineSceneSpec(
            id="s1_hook",
            type="KineticHookScene",
            durationInFrames=max(int(round(3.6 * fps * dur_scale)), 84),
            transitionType="wipe",
            transitionDurationInFrames=12,
            eyebrow="PRODUCT LAUNCH",
            headline=hook_head,
            accentWord=_pick_accent_word(hook_head),
            subline=tighten_headline(pitch, 10),
        ),
        TimelineSceneSpec(
            id="s2_broll",
            type="BrollCutawayScene",
            durationInFrames=max(int(round(4.0 * fps * dur_scale)), 90),
            transitionType="slide",
            transitionDurationInFrames=12,
            eyebrow="ПРОБЛЕМА",
            headline=tighten_headline("Рутина забирает лучшие часы", 6),
            accentWord="часы",
            subline=tighten_headline("Поиск формул, конспекты вручную, разрозненные файлы", 9),
            brollFile=broll_file,
            brollQuery=broll_query,
            noiseVariant="ribbons",
        ),
        TimelineSceneSpec(
            id="s3_reveal",
            type="AbstractRevealScene",
            durationInFrames=max(int(round(4.2 * fps * dur_scale)), 96),
            transitionType="fade",
            transitionDurationInFrames=12,
            eyebrow="ВСТРЕЧАЙТЕ",
            headline=tighten_headline(f"{prod} — новый стандарт", 6),
            accentWord=prod.split()[0],
            subline=tighten_headline("От фото задания до готового разбора", 9),
            noiseVariant="orbits",
        ),
        TimelineSceneSpec(
            id="s4_uimorph",
            type="UiMorphStageScene",
            durationInFrames=max(int(round(6.6 * fps * dur_scale)), 150),
            transitionType="slide",
            transitionDurationInFrames=12,
            eyebrow="ЖИВОЙ WORKFLOW",
            headline=tighten_headline("Один запрос. Полный материал.", 6),
            accentWord="материал",
            uiPrompt=ui_prompt,
            uiOutputTitle=f"{prod} — Структурный конспект",
            uiOutputBullets=ui_bullets,
            uiChartValues=[32, 54, 71, 88, 96],
            uiScreenshotFile=brief.attachments[0] if brief.attachments else None,
        ),
        TimelineSceneSpec(
            id="s5_bento",
            type="BentoFeatureGridScene",
            durationInFrames=max(int(round(5.0 * fps * dur_scale)), 120),
            transitionType="wipe",
            transitionDurationInFrames=12,
            eyebrow="АРХИТЕКТУРА",
            headline=tighten_headline("Создано для глубокого понимания", 6),
            accentWord="понимания",
            bentoItems=[
                BentoItemSpec(
                    title=tighten_headline(feat1, 4),
                    detail="Структурирует условия и шаги",
                    icon="bolt",
                    metricTag="AUTO",
                ),
                BentoItemSpec(
                    title=tighten_headline(feat2, 4),
                    detail="Чистая вёрстка и ключевые формулы",
                    icon="layers",
                    metricTag="DOCS",
                ),
                BentoItemSpec(
                    title=tighten_headline(feat3, 4),
                    detail="Встроенные визуализации данных",
                    icon="chart",
                    metricTag="DATA",
                ),
            ],
        ),
        TimelineSceneSpec(
            id="s6_contrast",
            type="ContrastSplitScene",
            durationInFrames=max(int(round(3.8 * fps * dur_scale)), 96),
            transitionType="fade",
            transitionDurationInFrames=12,
            eyebrow="ДО И ПОСЛЕ",
            headline=tighten_headline("От хаоса к ясности", 6),
            accentWord="ясности",
            beforeLabel="Без системы",
            beforeLines=[
                "Десятки вкладок и PDF",
                "Конспекты от руки часами",
                "Никаких наглядных графиков",
            ],
            afterLabel=f"С {prod}",
            afterLines=[
                "Единый разбор за один шаг",
                "Конспекты с графиками и схемами",
                "Всё проверено и под рукой",
            ],
        ),
        TimelineSceneSpec(
            id="s7_lockup",
            type="BrandLockupScene",
            durationInFrames=max(int(round(4.0 * fps * dur_scale)), 105),
            transitionType="fade",
            transitionDurationInFrames=0,
            eyebrow="PRODUCT LAUNCH",
            headline=tighten_headline(prod, 4),
            accentWord=prod.split()[0],
            subline=tighten_headline(pitch, 9),
            ctaText=brief.cta_text or "Попробовать сейчас",
            ctaSubtext="Доступно сегодня",
            noiseVariant="dot_grid",
        ),
    ]

    # If user explicitly gave verified metrics, insert/replace ContrastSplit with MetricProofScene
    if brief.verified_metrics:
        vm = brief.verified_metrics[0]
        num_clean = re.sub(r"[^0-9.]", "", vm.value) or "10"
        scenes[5] = TimelineSceneSpec(
            id="s6_metric",
            type="MetricProofScene",
            durationInFrames=scenes[5].durationInFrames,
            transitionType="fade",
            transitionDurationInFrames=12,
            eyebrow="ФАКТЫ",
            headline=tighten_headline(vm.label, 6),
            accentWord="",
            metricValue=float(num_clean),
            metricSuffix=vm.suffix,
            metricLabel=vm.label,
            metricSource=vm.source or "Данные пользователя",
            metricIsDemo=False,
        )

    return VideoTimelineSpec(
        jobId=job_id,
        fps=fps,
        width=width,
        height=height,
        aspectRatio=brief.aspect_ratio,
        visualPreset=brief.visual_preset,
        productName=prod,
        audioMode=brief.audio_mode,
        musicFile=music_file,
        musicVolume=0.24 if voiceover_file else 0.72,
        voiceoverFile=voiceover_file,
        scenes=scenes,
    )


async def build_timeline_spec(
    brief: CreativeBrief,
    plan: CreativePlan,
    *,
    beat_map: BeatMapSpec,
    sfx_catalog: dict[str, dict[str, Any]],
    broll_map: dict[str, str | None],
    job_id: str,
    music_file: str,
    voiceover_file: str | None = None,
    fps: int = 30,
) -> VideoTimelineSpec:
    """Produces beat-synced VideoTimelineSpec via FreeAIRouter with deterministic fallback."""
    base_spec = _build_deterministic_timeline(
        brief,
        plan,
        broll_map,
        job_id=job_id,
        music_file=music_file,
        voiceover_file=voiceover_file,
        fps=fps,
    )

    if (
        os.getenv("KNOWLY_OFFLINE") != "1"
        and (os.getenv("GEMINI_API_KEY") or os.getenv("GROQ_API_KEY"))
        and os.getenv("KNOWLY_DISABLE_VIDEO_DIRECTOR_LLM") != "1"
    ):
        try:
            from app.ai_router import FreeAIRouter

            router = FreeAIRouter()
            # Ask LLM only for razor-sharp copy & scene text refinements, preserving exact asset paths/dimensions
            prompt = (
                f"Product: {brief.product_name}\n"
                f"Pitch: {brief.one_line_pitch}\n"
                f"Key features: {brief.key_features}\n"
                f"Verified metrics (DO NOT INVENT ANY IF EMPTY): {brief.verified_metrics}\n"
                f"Preset: {brief.visual_preset}, Aspect: {brief.aspect_ratio}, Language: {brief.language}\n"
                f"Current baseline spec:\n{base_spec.model_dump_json()}"
            )
            llm_spec = await router.chat_structured(
                VideoTimelineSpec,
                prompt=prompt,
                system_prompt=DIRECTOR_SYSTEM_PROMPT,
                role="reasoning_code",
                max_tokens=3200,
            )
            if 5 <= len(llm_spec.scenes) <= 8:
                # Re-anchor immutable technical fields from our deterministic pipeline
                llm_spec.jobId = job_id
                llm_spec.fps = fps
                llm_spec.width = base_spec.width
                llm_spec.height = base_spec.height
                llm_spec.aspectRatio = base_spec.aspectRatio
                llm_spec.visualPreset = base_spec.visualPreset
                llm_spec.productName = base_spec.productName
                llm_spec.audioMode = base_spec.audioMode
                llm_spec.musicFile = base_spec.musicFile
                llm_spec.musicVolume = base_spec.musicVolume
                llm_spec.voiceoverFile = base_spec.voiceoverFile
                if llm_spec.scenes[0].type != "KineticHookScene":
                    llm_spec.scenes[0].type = "KineticHookScene"
                if llm_spec.scenes[-1].type != "BrandLockupScene":
                    llm_spec.scenes.append(base_spec.scenes[-1])
                else:
                    lockup = llm_spec.scenes[-1]
                    if not lockup.ctaText:
                        lockup.ctaText = base_spec.scenes[-1].ctaText
                    if not lockup.ctaSubtext:
                        lockup.ctaSubtext = base_spec.scenes[-1].ctaSubtext
                    if base_spec.productName.lower() not in lockup.headline.lower():
                        lockup.headline = base_spec.scenes[-1].headline
                        lockup.accentWord = base_spec.scenes[-1].accentWord
                for sc in llm_spec.scenes:
                    if sc.type == "BrollCutawayScene":
                        sc.brollFile = broll_map.get(sc.brollQuery or "") or next(
                            (v for v in broll_map.values() if v), None
                        )
                    if sc.type == "MetricProofScene" and not brief.verified_metrics:
                        sc.metricIsDemo = True
                        if not sc.metricSource:
                            sc.metricSource = "Пример расчёта"
                base_spec = llm_spec
        except Exception as exc:
            _log.warning("LLM director failed, using deterministic high-craft spec: %s", exc)

    validate_no_cliches_and_word_limits(base_spec)
    return snap_timeline_to_beats(base_spec, beat_map, sfx_catalog)
