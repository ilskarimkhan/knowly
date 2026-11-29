"""app/video_agent/intake.py - Stateful 'Analyze First, Render After Approval' intake gate."""

from __future__ import annotations

import logging
import os
import re
import time
from typing import Any

from dotenv import load_dotenv

from app.video_agent.schemas import (
    PRESET_META,
    AspectRatio,
    AudioMode,
    CreativeBrief,
    CreativePlan,
    IntakeSession,
    IntakeSessionState,
    IntakeTurnResult,
    PlanScenePreview,
    VisualPresetId,
    tighten_headline,
)
from app.video_agent.spec_lock import parse_locked_video_spec

load_dotenv()

_log = logging.getLogger("knowly.video_agent.intake")

_SESSION_CACHE: dict[str, IntakeSession] = {}

VIDEO_INTAKE_PROMPT = """Ты ведущий продюсер Product Launch видео (уровень Apple, Anthropic, Google, Linear).
Проанализируй сообщение пользователя и список вложений.
Извлеки ТОЛЬКО реально указанные данные:
- product_name: название продукта (пусто, если пользователь не назвал продукт)
- one_line_pitch: суть продукта / главный результат в 1 короткой фразе
- key_features: 2–3 ключевые функции из слов пользователя (НЕ выдумывай фичи, которых не было)
- verified_metrics: ТОЛЬКО реальные цифры от пользователя (НИКОГДА не выдумывай метрики!)
- cta_text: призыв к действию (если упомянут)
- aspect_ratio: "16:9" или "9:16"
- duration_sec: целое число от 25 до 40 (по умолчанию 30)
- visual_preset: "apple_obsidian" | "anthropic_editorial" | "google_clean" | "linear_monochrome"
- audio_mode: "music_and_sfx_only" | "with_voiceover"
- skip_confirmation: true ТОЛЬКО если пользователь явно написал "сразу рендери без вопросов" (или точный эквивалент).
"""

_CONFIRM_WORDS = (
    "да",
    "давай",
    "погнали",
    "ок",
    "okay",
    "ok",
    "делай",
    "запускай",
    "рендери",
    "подтверждаю",
    "утверждаю",
    "старт",
    "go",
    "yes",
    "approve",
    "render",
)

_CANCEL_WORDS = ("отмена", "отмени", "отбой", "не надо", "стоп", "cancel")

_GENERIC_PRODUCT_WORDS = {
    "крутой",
    "продукт",
    "product",
    "launch",
    "видос",
    "видео",
    "ролик",
    "видеоролик",
    "промо",
    "запуск",
    "сервис",
    "приложение",
    "платформа",
}


def _ensure_intake_table(conn: Any) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS video_intake_sessions(
          session_id TEXT PRIMARY KEY,
          state TEXT NOT NULL,
          payload_json TEXT NOT NULL,
          updated_at DOUBLE PRECISION NOT NULL
        )
        """
    )


def _save_session(session: IntakeSession) -> None:
    session.updated_at = time.time()
    _SESSION_CACHE[session.session_id] = session
    try:
        from app.db import db

        with db(write=True) as c:
            _ensure_intake_table(c)
            c.execute(
                "INSERT INTO video_intake_sessions (session_id, state, payload_json, updated_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(session_id) DO UPDATE SET state=excluded.state, "
                "payload_json=excluded.payload_json, updated_at=excluded.updated_at",
                (
                    session.session_id,
                    session.state.value,
                    session.model_dump_json(),
                    session.updated_at,
                ),
            )
    except Exception as exc:
        _log.debug("Intake DB save fallback to memory (%s): %s", session.session_id, exc)


def get_intake_session(session_id: str) -> IntakeSession | None:
    if session_id in _SESSION_CACHE:
        return _SESSION_CACHE[session_id]
    try:
        from app.db import db

        with db(write=False) as c:
            _ensure_intake_table(c)
            row = c.execute(
                "SELECT payload_json FROM video_intake_sessions WHERE session_id=?",
                (session_id,),
            ).fetchone()
            if row and row[0]:
                sess = IntakeSession.model_validate_json(row[0])
                _SESSION_CACHE[session_id] = sess
                return sess
    except Exception:
        pass
    return None


def clear_intake_session(session_id: str) -> None:
    _SESSION_CACHE.pop(session_id, None)
    try:
        from app.db import db

        with db(write=True) as c:
            _ensure_intake_table(c)
            c.execute("DELETE FROM video_intake_sessions WHERE session_id=?", (session_id,))
    except Exception:
        pass


def has_active_intake_session(session_id: str) -> bool:
    sess = get_intake_session(session_id)
    return bool(
        sess
        and sess.state
        in (
            IntakeSessionState.ANALYZING,
            IntakeSessionState.NEEDS_CLARIFICATION,
            IntakeSessionState.AWAITING_PLAN_APPROVAL,
        )
    )


def mark_session_done(session_id: str) -> None:
    sess = get_intake_session(session_id)
    if sess:
        sess.state = IntakeSessionState.DONE
        _save_session(sess)


def _detect_preset(low: str, existing: VisualPresetId = "apple_obsidian") -> VisualPresetId:
    if any(k in low for k in ("anthropic", "антропик", "swiss editorial", "терракот")):
        return "anthropic_editorial"
    if any(k in low for k in ("google clean", "google_clean", "clean studio", "stripe")):
        return "google_clean"
    if any(k in low for k in ("linear", "линеар", "monochrome", "монохром", "precision_mono")):
        return "linear_monochrome"
    if any(k in low for k in ("apple", "эппл", "obsidian", "обсидиан")):
        return "apple_obsidian"
    return existing


def _detect_aspect(low: str, existing: AspectRatio = "16:9") -> AspectRatio:
    return parse_locked_video_spec(low, fallback_aspect=existing).aspect_ratio


def _detect_audio_mode(low: str, existing: AudioMode = "music_and_sfx_only") -> AudioMode:
    if any(
        k in low
        for k in (
            "без диктора",
            "без озвуч",
            "только музык",
            "музыка и sfx",
            "music_and_sfx_only",
        )
    ):
        return "music_and_sfx_only"
    if any(
        k in low for k in ("с диктор", "с озвуч", "озвучк", "голос", "with_voiceover", "voiceover")
    ):
        return "with_voiceover"
    return existing


def _extract_duration(low: str, existing: int = 30) -> int:
    m = re.search(r"\b(\d{2})\s*(?:сек|секунд|s|sec)\b", low)
    if m:
        val = int(m.group(1))
        return max(25, min(40, val))
    return existing


def _extract_product_name(text: str) -> str:
    # Look for explicit named product patterns: "сервиса Knowly", "для AI-инструмента Human", "продукт X"
    patterns = [
        r"(?:для|про|о|запуск)\s+(?:AI[- ]сервиса|AI[- ]инструмента|ИИ[- ]инструмента|сервиса|инструмента|продукта|приложения|платформы)\s+([A-Za-zА-Яа-яЁё0-9][A-Za-zА-Яа-яЁё0-9 ._-]{1,36}?)(?=\s*[:.,!?—\-]|$|\s+(?:который|которая|он|она|парсит|делает|помогает))",
        r"(?:продукт|сервис|инструмент|платформа|бренд)\s*[:—-]\s*([A-Za-zА-Яа-яЁё0-9][A-Za-zА-Яа-яЁё0-9 ._-]{1,36}?)(?=\s*[:.,!?—\-]|$)",
        r"«([^»]{2,40})»",
    ]
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            cand = m.group(1).strip(" .,:;!\"'«»")
            if cand and cand.lower() not in _GENERIC_PRODUCT_WORDS:
                return cand

    # Fallback: capitalized / branded Latin token like Knowly, Linear, Notion, AcmeAI
    for tok in re.findall(r"\b([A-Z][A-Za-z0-9]{2,}(?:\s+(?:AI|[0-9]+(?:\.[0-9]+)?))?)\b", text):
        if tok.lower() not in _GENERIC_PRODUCT_WORDS and tok.lower() not in (
            "product",
            "launch",
            "apple",
            "anthropic",
            "google",
            "linear",
            "youtube",
            "reels",
            "shorts",
            "ai",
            "sfx",
        ):
            return tok.strip()
    return ""


def _extract_features_and_pitch(text: str, product_name: str) -> tuple[str, list[str]]:
    from app.video_agent.copywriter import strip_raw_speech_fillers

    clean = text.strip()
    pitch = ""
    features: list[str] = []

    sep_match = re.search(r"(?:[:—]| - )", clean)
    if sep_match:
        after_sep = clean[sep_match.end() :]
        clause = re.split(
            r"\.\s*(?=\d{2}:\d|\d+\s*сек|т[её]мн|светл|стиль|только\s+музык|с\s+озвуч)",
            after_sep,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0].strip(" .")
        clause = strip_raw_speech_fillers(clause)
        if clause and len(clause.split()) >= 2:
            pitch = clause[:140]
            parts = re.split(r"\s*(?:,|;|\bи\b|\bа\s+также\b)\s*", clause)
            for p in parts:
                p_clean = strip_raw_speech_fillers(p)
                if len(p_clean.split()) >= 2 and not re.match(
                    r"^(?:\d+:\d+|\d+\s*сек|стиль|только\s+музык)", p_clean, re.IGNORECASE
                ):
                    features.append(p_clean[:64])

    if not pitch:
        m_desc = re.search(
            r"(?:который|которая|чтобы|помогает|созда[её]т|делает|парсит|понимает|собирает|автоматизирует|умеет)\s+([^.!?\n]{8,120})",
            clean,
            re.IGNORECASE,
        )
        if m_desc:
            pitch = strip_raw_speech_fillers(m_desc.group(0))
            for part in re.split(r"\s*(?:,|;|\bи\b)\s*", m_desc.group(1)):
                pt = strip_raw_speech_fillers(part)
                if len(pt.split()) >= 2:
                    features.append(pt[:64])

    if not features and product_name and len(clean.split()) >= 7:
        for chunk in re.split(r"[,;]+", clean):
            ck = strip_raw_speech_fillers(chunk)
            if (
                len(ck.split()) >= 3
                and "сделай" not in ck.lower()
                and "стиль" not in ck.lower()
                and "сек" not in ck.lower()
            ):
                features.append(ck[:64])

    dedup: list[str] = []
    for f in features:
        if f and f not in dedup:
            dedup.append(f)
    return pitch[:140], dedup[:3]


def _extract_brief_deterministic(
    message: str,
    existing: CreativeBrief | None = None,
    attachments: list[str] | None = None,
) -> CreativeBrief:
    brief = existing.model_copy(deep=True) if existing else CreativeBrief()
    low = message.lower().strip()

    if attachments:
        for att in attachments:
            if att and att not in brief.attachments:
                brief.attachments.append(att)

    from app.video_agent.creative_matrix import detect_explicit_visual_world

    brief.aspect_ratio = _detect_aspect(low, brief.aspect_ratio)
    brief.duration_sec = _extract_duration(low, brief.duration_sec)
    brief.visual_preset = _detect_preset(low, brief.visual_preset)
    exp_world = detect_explicit_visual_world(low)
    if exp_world:
        brief.explicit_visual_world = exp_world
    brief.audio_mode = _detect_audio_mode(low, brief.audio_mode)

    if any(
        phrase in low
        for phrase in ("сразу рендери без вопросов", "без вопросов", "render without asking")
    ):
        brief.skip_confirmation = True

    prod = _extract_product_name(message)
    if prod:
        brief.product_name = prod

    pitch, feats = _extract_features_and_pitch(message, brief.product_name)
    if pitch and (not brief.one_line_pitch or len(pitch) > len(brief.one_line_pitch)):
        brief.one_line_pitch = pitch
    if feats:
        merged = list(brief.key_features)
        for ft in feats:
            if ft not in merged:
                merged.append(ft)
        brief.key_features = merged[:3]

    # Explicit slogan replacement inside edit turn (e.g. "поменяй слоган в 1-й сцене на '...'")
    m_slogan = re.search(
        r"(?:поменяй|измени|замени)\s+слоган(?:\s+в\s+1-?[йо]?\s+сцене)?\s+на\s+[«\"']?([^»\"'\n]{3,70})[»\"']?",
        message,
        re.IGNORECASE,
    )
    if m_slogan:
        brief.user_notes.append(f"scene_1_headline={m_slogan.group(1).strip()}")

    m_cta = re.search(r"(?:cta|кнопка|призыв)\s*[:—-]\s*([^\n.;]{3,40})", message, re.IGNORECASE)
    if m_cta:
        brief.cta_text = m_cta.group(1).strip()

    if message.strip() and message.strip() not in brief.user_notes:
        brief.user_notes.append(message.strip()[:220])

    return brief


def _missing_critical_fields(brief: CreativeBrief) -> list[str]:
    missing: list[str] = []
    if not brief.product_name.strip():
        missing.append("product_name")
    if not brief.one_line_pitch.strip() and not brief.key_features:
        missing.append("key_features")
    return missing


def _build_clarification_reply(brief: CreativeBrief, missing: list[str]) -> tuple[str, list[str]]:
    preset_lbl = PRESET_META[brief.visual_preset]["label"]
    understood_parts = []
    if brief.product_name:
        understood_parts.append(f"продукт **{brief.product_name}**")
    if brief.one_line_pitch:
        understood_parts.append(f"суть: _{brief.one_line_pitch}_")
    understood_parts.append(f"формат `{brief.aspect_ratio}`, ~`{brief.duration_sec}с`")
    understood_parts.append(f"стиль `{preset_lbl}`")

    questions: list[str] = []
    if "product_name" in missing or "key_features" in missing:
        questions.append(
            "1. **О каком продукте ролик и какие 2–3 главные фичи показать?** (Например: *«AI-сервис Knowly: парсит домашки и делает учебные конспекты с графиками»*)."
        )
    questions.append(
        f"2. **Формат и стиль оставляем дефолтными?** (По умолчанию: `{brief.aspect_ratio}` {brief.duration_sec}с, стиль **{preset_lbl}** — можно выбрать Anthropic Editorial, Google Clean или Linear)."
    )
    questions.append(
        "3. **Звук:** оставляем чистую музыку + процедурные SFX в бит (рекомендую), или добавить дикторскую озвучку + прислать ваши скриншоты/метрики?"
    )

    msg = (
        "🎬 **Сначала соберу точный бриф для Product Launch ролика.**\n\n"
        f"**Что я уже понял:** {', '.join(understood_parts)}.\n\n"
        "**Уточни, пожалуйста, пару деталей:**\n" + "\n".join(questions[:3])
    )
    return msg, questions[:3]


def _default_hook_headline(brief: CreativeBrief) -> str:
    for note in brief.user_notes:
        if note.startswith("scene_1_headline="):
            return tighten_headline(note.split("=", 1)[1], max_words=7)
    if brief.one_line_pitch:
        words = brief.one_line_pitch.split()
        if len(words) <= 6:
            return brief.one_line_pitch[:60]
    return tighten_headline(f"Новый ритм с {brief.product_name}", max_words=5)


def build_creative_plan(brief: CreativeBrief) -> CreativePlan:
    """Builds a dynamic multi-contrast Creative Plan before touching Remotion render."""
    preset = PRESET_META[brief.visual_preset]
    prod = brief.product_name or "Продукт"
    feat1 = (
        brief.key_features[0]
        if len(brief.key_features) >= 1
        else (brief.one_line_pitch or "Понимает ваш контекст")
    )
    feat2 = brief.key_features[1] if len(brief.key_features) >= 2 else "Убирает рутину"

    hook_h = _default_hook_headline(brief)
    dur = float(brief.duration_sec)
    s_durs = [
        round(dur * 0.08, 1),
        round(dur * 0.09, 1),
        round(dur * 0.09, 1),
        round(dur * 0.10, 1),
        round(dur * 0.18, 1),
        round(dur * 0.15, 1),
        round(dur * 0.10, 1),
        round(dur * 0.10, 1),
        round(dur * 0.11, 1),
    ]
    if s_durs[-1] < 3.2:
        s_durs[-1] = 3.2

    raw_scenes = [
        (
            "KineticHookScene",
            hook_h,
            "Светлая вспышка: мгновенный старт с кадра 0",
            "light",
            None,
            ["sub_impact"],
        ),
        (
            "BrollCutawayScene",
            tighten_headline("Меньше шума. Больше смысла.", 4),
            "Реальное фото/видео B-Roll с единой цветокоррекцией",
            "media",
            "minimalist architecture light shadow modern",
            ["ui_click"],
        ),
        (
            "MaskedTypeScene",
            "ЯСНОСТЬ",
            "Видео/текстура внутри гигантских букв + zoom-cut",
            "dark",
            None,
            ["air_whoosh"],
        ),
        (
            "FluidAuraScene",
            tighten_headline(f"Представляем {prod}", 4),
            "Объёмная цветовая аура + 3D сетка в басовый дроп",
            "dark",
            None,
            ["riser", "sub_impact"],
        ),
        (
            "UiMorphStageScene",
            tighten_headline("От идеи до результата", 4),
            f"3D-сцена с камерой на промпте: «{feat1}»",
            "dark",
            None,
            ["key_tick", "ui_click"],
        ),
        (
            "RapidKineticBeatsScene",
            tighten_headline(feat1, 4),
            f"3 быстрых удара в бит ({feat1} · {feat2})",
            "accent",
            None,
            ["sub_impact", "ui_click"],
        ),
        (
            "BrollCutawayScene",
            tighten_headline("Время снова ваше", 4),
            "Второй визуальный акцент (B-Roll + grain)",
            "media",
            "calm minimalist desk sunlight coffee studio",
            ["air_whoosh"],
        ),
        (
            "ContrastSplitScene",
            tighten_headline("До и после", 4),
            "Светлая шторка сравнения «Раньше → Сейчас»",
            "light",
            None,
            ["ui_click"],
        ),
        (
            "BrandLockupScene",
            tighten_headline(prod, 4),
            f"Крупная типографика + CTA «{brief.cta_text or 'Попробовать сейчас'}»",
            "dark",
            None,
            ["glass_chime"],
        ),
    ]

    previews: list[PlanScenePreview] = []
    t_cur = 0.0
    for idx, (stype, head, sub, smode, bq, cues) in enumerate(raw_scenes, start=1):
        d_s = s_durs[idx - 1]
        previews.append(
            PlanScenePreview(
                index=idx,
                scene_type=stype,  # type: ignore[arg-type]
                start_sec=round(t_cur, 1),
                duration_sec=d_s,
                headline=head,
                subtext=sub,
                surface_mode=smode,  # type: ignore[arg-type]
                broll_query=bq,
                sfx_cues=cues,
            )
        )
        t_cur += d_s

    audio_desc = (
        "Многосекционный Launch-трек (-14 dB) + мягко фильтрованные / студийные SFX (-6 dB) строго в биты"
        if brief.audio_mode == "music_and_sfx_only"
        else "Музыка с авто-приглушением (ducking) + диктор edge-tts + SFX"
    )
    broll_note = (
        "Автопоиск HD B-Roll (Pixabay / Wikimedia / NASA) + редакционные фото с Vision-фильтром"
    )

    scene_lines = [
        f"  {s.index}. `[{s.start_sec:.1f}s – {s.start_sec + s.duration_sec:.1f}s]` **{s.scene_type}** — «{s.headline}» ({s.subtext})"
        for s in previews
    ]
    res_label = (
        "1080×1920 (9:16)"
        if brief.aspect_ratio == "9:16"
        else ("1080×1080 (1:1)" if brief.aspect_ratio == "1:1" else "1920×1080 (16:9)")
    )
    formatted = (
        f"🎥 **Creative Plan — Product Launch для {prod}**\n\n"
        f"• **Стиль:** {preset['label']}\n"
        f"• **Палитра:** {preset['palette']}\n"
        f"• **Шрифты:** {preset['font_pair']}\n"
        f"• **Формат и длительность:** `{res_label}`, ~`{brief.duration_sec}с`, `30 fps`\n"
        f"• **Звук и SFX:** {audio_desc}\n"
        f"• **B-Roll:** {broll_note}\n\n"
        f"**Раскадровка ({len(previews)} сцен, монтаж в бит):**\n"
        + "\n".join(scene_lines)
        + "\n\nЗапускать рендер по этому плану или внесём правки?"
    )

    return CreativePlan(
        brief=brief,
        preset_summary=preset["label"],
        palette_summary=preset["palette"],
        font_pair=preset["font_pair"],
        scenes=previews,
        broll_notes=broll_note,
        sfx_notes=audio_desc,
        formatted_message=formatted,
    )


async def _llm_enrich_brief(
    message: str,
    brief: CreativeBrief,
    attachments: list[str] | None = None,
) -> CreativeBrief:
    """Optionally enriches deterministic brief with FreeAIRouter structured extraction when online."""
    if os.getenv("KNOWLY_OFFLINE") == "1" or (
        not os.getenv("GROQ_API_KEY") and not os.getenv("GEMINI_API_KEY")
    ):
        return brief
    try:
        from app.ai_router import FreeAIRouter

        router = FreeAIRouter()
        att_txt = f"\nAttachments: {attachments}" if attachments else ""
        llm_brief = await router.chat_structured(
            CreativeBrief,
            prompt=f"Current brief JSON: {brief.model_dump_json()}\nUser message: {message}{att_txt}",
            system_prompt=VIDEO_INTAKE_PROMPT,
            role="fast_nlu",
            max_tokens=900,
        )
        # Preserve already verified fields and guard against hallucinated metrics
        merged = brief.model_copy(deep=True)
        if llm_brief.product_name and not merged.product_name:
            merged.product_name = llm_brief.product_name.strip()
        if llm_brief.one_line_pitch and not merged.one_line_pitch:
            merged.one_line_pitch = llm_brief.one_line_pitch.strip()
        if llm_brief.key_features and not merged.key_features:
            merged.key_features = [f.strip() for f in llm_brief.key_features[:3] if f.strip()]
        if llm_brief.cta_text and not merged.cta_text:
            merged.cta_text = llm_brief.cta_text.strip()
        return merged
    except Exception as exc:
        _log.debug("LLM intake enrichment skipped, keeping deterministic brief: %s", exc)
        return brief


def _is_confirmation(low: str) -> bool:
    clean = re.sub(r"[!.,?]+", "", low).strip()
    if clean in _CONFIRM_WORDS:
        return True
    tokens = clean.split()
    return (
        len(tokens) <= 4
        and any(t in _CONFIRM_WORDS for t in tokens)
        and not any(
            w in clean
            for w in (
                "но ",
                "поменяй",
                "измени",
                "сделай",
                "стиль",
                "формат",
                "9:16",
                "16:9",
                "1:1",
                "квадрат",
            )
        )
    )


def _is_cancellation(low: str) -> bool:
    clean = re.sub(r"[!.,?]+", "", low).strip()
    return clean in _CANCEL_WORDS or any(clean.startswith(c) for c in _CANCEL_WORDS)


async def process_intake_message(
    session_id: str,
    message: str,
    *,
    attachments: list[str] | None = None,
) -> IntakeTurnResult:
    """State-machine gate: never renders on vague input or without explicit plan approval."""
    clean_msg = (message or "").strip()
    low = clean_msg.lower()
    session = get_intake_session(session_id)

    if session and _is_cancellation(low):
        clear_intake_session(session_id)
        return IntakeTurnResult(
            session_id=session_id,
            state=IntakeSessionState.DONE,
            reply_text="👌 Остановил подготовку ролика. Если захочешь начать заново — просто напиши идею!",
            brief=CreativeBrief(),
            should_render=False,
        )

    if session is None or session.state == IntakeSessionState.DONE:
        session = IntakeSession(session_id=session_id, state=IntakeSessionState.ANALYZING)

    session.history.append({"role": "user", "text": clean_msg})

    # If awaiting plan approval and user confirms -> RENDERING!
    if session.state == IntakeSessionState.AWAITING_PLAN_APPROVAL and _is_confirmation(low):
        session.state = IntakeSessionState.RENDERING
        _save_session(session)
        return IntakeTurnResult(
            session_id=session_id,
            state=IntakeSessionState.RENDERING,
            reply_text="🚀 Принято! Собираю сцену в биты, фильтрую B-Roll, проверяю Contact Sheet через Vision QA и рендерю финальный MP4...",
            brief=session.brief,
            plan=session.plan,
            should_render=True,
        )

    # Extract & merge new user details/edits into CreativeBrief
    updated_brief = _extract_brief_deterministic(
        clean_msg,
        existing=session.brief,
        attachments=attachments,
    )
    updated_brief = await _llm_enrich_brief(clean_msg, updated_brief, attachments=attachments)
    session.brief = updated_brief

    missing = _missing_critical_fields(updated_brief)
    session.missing_fields = missing

    if missing:
        reply_text, questions = _build_clarification_reply(updated_brief, missing)
        session.state = IntakeSessionState.NEEDS_CLARIFICATION
        session.questions = questions
        session.history.append({"role": "assistant", "text": reply_text})
        _save_session(session)
        return IntakeTurnResult(
            session_id=session_id,
            state=IntakeSessionState.NEEDS_CLARIFICATION,
            reply_text=reply_text,
            brief=updated_brief,
            plan=None,
            should_render=False,
        )

    # All critical info present: build Creative Plan
    plan = build_creative_plan(updated_brief)
    session.plan = plan

    if updated_brief.skip_confirmation:
        session.state = IntakeSessionState.RENDERING
        _save_session(session)
        return IntakeTurnResult(
            session_id=session_id,
            state=IntakeSessionState.RENDERING,
            reply_text="🚀 Бриф полный, флаг быстрого запуска активен — начинаю рендер!",
            brief=updated_brief,
            plan=plan,
            should_render=True,
        )

    session.state = IntakeSessionState.AWAITING_PLAN_APPROVAL
    session.history.append({"role": "assistant", "text": plan.formatted_message})
    _save_session(session)
    return IntakeTurnResult(
        session_id=session_id,
        state=IntakeSessionState.AWAITING_PLAN_APPROVAL,
        reply_text=plan.formatted_message,
        brief=updated_brief,
        plan=plan,
        should_render=False,
    )


def reset_all_intake_sessions_for_tests() -> None:
    _SESSION_CACHE.clear()
