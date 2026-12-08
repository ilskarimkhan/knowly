"""app/brain_orchestrator.py - Unified Tiered Orchestrator Facade for Knowly.

Acts as the single cognitive ingress for both Telegram Worker and REST API:
- Level 1 (Fast-Path, <200ms): Reflex Gate semantic NLU, Socratic Tutor, direct renders,
  and Human-in-the-Loop staged proposals.
- Level 2 (Deep ReAct, max 3 steps): Multi-step macro-tool orchestration via AgenticEngine.
"""

from __future__ import annotations

import asyncio
import base64
import html
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.agentic_engine import (
    CompareOptionsMCDATool,
    CuratedNewsDigestTool,
    EditArtifactTool,
    FsrsReviewTool,
    GenerateStudyArtifactTool,
    GenerateVideoTool,
    IntegrationsHubTool,
    ManageTasksTool,
    ProactiveDigestTool,
    ResearchTopicTool,
    SearchEducationalVideosTool,
    StageTaskProposalTool,
    WebWatchTargetTool,
    consume_staged_proposal,
    get_default_engine,
)
from app.reflex_gate import (
    IntentType,
    StructuredIntent,
    classify_intent_fast,
    extract_deterministic_intent,
)
from app.session_context import (
    get_active_visual,
    get_session_summary_for_llm,
    get_socratic_state,
    get_user_session,
    record_visual_artifact,
    reset_socratic_state,
)

_log = logging.getLogger("knowly.brain_orchestrator")


@dataclass
class OrchestratorResult:
    text: str
    reply_markup: dict[str, Any] | None = None
    photo_bytes: bytes | None = None
    photo_filename: str = ""
    file_bytes: bytes | None = None
    filename: str = ""
    format: str = "text"
    action_type: str = "chat"
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "reply_markup": self.reply_markup,
            "has_photo": self.photo_bytes is not None,
            "has_file": self.file_bytes is not None,
            "filename": self.filename,
            "photo_filename": self.photo_filename,
            "format": self.format,
            "action_type": self.action_type,
            "metadata": self.metadata,
        }


_VIDEO_ATTACHMENT_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".mp4", ".mov", ".webm"}


def _collect_recent_video_attachments(user_id: str, max_age_sec: float = 1800.0) -> list[str]:
    """Returns recently uploaded local image/video paths for the user's video brief."""
    try:
        sess = get_user_session(user_id)
        now = time.time()
        found: list[str] = []
        for ref in reversed(getattr(sess, "uploaded_files", []) or []):
            p_str = str(getattr(ref, "path", "") or "").strip()
            if not p_str:
                continue
            p = Path(p_str)
            if p.suffix.lower() not in _VIDEO_ATTACHMENT_EXTS:
                continue
            ts = float(getattr(ref, "uploaded_at", 0.0) or 0.0)
            if ts and (now - ts) > max_age_sec:
                continue
            if p.is_file() and p_str not in found:
                found.append(p_str)
                if len(found) >= 4:
                    break
        return found
    except Exception:
        return []


def _build_launch_video_result(
    user_id: str,
    report: Any,
    spec: Any,
    mp4_bytes: bytes,
    *,
    edited_scene_index: int | None = None,
) -> OrchestratorResult:
    """Saves last rendered video metadata/manifest for quick scene edits and formats Telegram reply."""
    from app.telegram_ui import button, inline
    from app.video_agent.intake import save_last_rendered_video

    prod_name = str(getattr(spec, "productName", "") or "Product")
    aspect_ratio = str(getattr(spec, "aspectRatio", "") or "16:9")
    scenes_summary: list[dict[str, Any]] = []

    props_str = str(getattr(report, "props_path", "") or "").strip()
    if props_str and Path(props_str).is_file():
        try:
            from app.video_agent.schemas import BespokeRenderManifest

            mf = BespokeRenderManifest.model_validate_json(
                Path(props_str).read_text(encoding="utf-8")
            )
            prod_name = mf.storyboard.topic_summary.split("—")[0].strip() or prod_name
            if getattr(spec, "productName", ""):
                prod_name = str(spec.productName)
            aspect_ratio = mf.aspect_ratio or aspect_ratio
            scenes_summary = [
                {
                    "index": idx + 1,
                    "title": sc.title,
                    "headline": sc.headline,
                    "subline": sc.subline,
                    "primitive": sc.kinetic_primitive,
                }
                for idx, sc in enumerate(mf.storyboard.scenes)
            ]
        except Exception:
            pass

    if not scenes_summary:
        for idx, sc in enumerate(getattr(spec, "scenes", []) or []):
            scenes_summary.append(
                {
                    "index": idx + 1,
                    "title": str(getattr(sc, "id", "") or f"Сцена {idx + 1}"),
                    "headline": str(getattr(sc, "headline", "") or ""),
                    "subline": str(getattr(sc, "subline", "") or ""),
                    "primitive": str(getattr(sc, "type", "") or ""),
                }
            )

    if props_str:
        save_last_rendered_video(
            user_id,
            manifest_path=props_str,
            product_name=prod_name,
            aspect_ratio=aspect_ratio,
            scenes=scenes_summary,
        )

    safe_prod = re.sub(r"[^A-Za-z0-9_-]+", "_", prod_name).strip("_") or "Product"
    ratio_tag = "9x16" if aspect_ratio == "9:16" else ("1x1" if aspect_ratio == "1:1" else "16x9")
    title_line = (
        f"✏️ <b>Сцена #{edited_scene_index} для «{html.escape(prod_name)}» обновлена!</b>"
        if edited_scene_index is not None
        else f"🎬 <b>Product Launch видео для «{html.escape(prod_name)}» готово!</b>"
    )
    caption = (
        f"{title_line}\n"
        f"• Формат: <code>{report.width}×{report.height}</code> "
        f"(<code>{report.fps:.0f} fps</code>, <code>{report.vcodec}/{report.pix_fmt}</code>)\n"
        f"• Длительность: <code>{report.duration_sec:.1f}с</code> • QA итераций: <code>{report.qa_iterations}</code>"
    )
    kb = inline([button("✏️ Править сцену", "video_edit_scenes")])
    return OrchestratorResult(
        text=caption,
        reply_markup=kb,
        file_bytes=mp4_bytes,
        filename=f"{safe_prod}_Launch_{ratio_tag}.mp4",
        format="mp4",
        action_type="generate_video",
        metadata={**report.model_dump(), "parse_mode": "HTML"},
    )


def _active_visual_to_dict(user_id: str) -> dict[str, Any] | None:
    vis = get_active_visual(user_id)
    if not vis:
        return None
    return {
        "entity": vis.entity,
        "title": vis.title,
        "topic": vis.topic,
        "subject": vis.subject,
        "visual_type": vis.visual_type,
        "code": vis.code,
    }


def _is_explicit_escape_from_socratic(text: str) -> bool:
    det = extract_deterministic_intent(text)
    if det.intent not in (IntentType.CHAT, IntentType.SOCRATIC_STEP):
        return True
    low = text.lower()
    return any(
        kw in low
        for kw in (
            "нарисуй",
            "изобрази",
            "сделай фото",
            "следи за страниц",
            "сравни отели",
            "сравни билеты",
            "запланируй занятие",
            "проверь сайт",
        )
    )


def _parse_deadline_str(deadline_raw: str, timezone_name: str | ZoneInfo = "UTC") -> datetime:
    """Parses Russian relative deadlines ('завтра в 16:30', 'сегодня в 19:00') or ISO timestamps."""
    if isinstance(timezone_name, ZoneInfo):
        tz = timezone_name
    else:
        try:
            tz = ZoneInfo(str(timezone_name))
        except ZoneInfoNotFoundError:
            tz = ZoneInfo("UTC")

    clean = (deadline_raw or "").strip()
    if clean:
        try:
            dt = datetime.fromisoformat(clean)
            return dt if dt.tzinfo else dt.replace(tzinfo=tz)
        except ValueError:
            pass

    now = datetime.now(tz)
    low = clean.lower()
    day_offset = 2 if "послезавтра" in low else (0 if "сегодня" in low else 1)
    target_date = now.date() + timedelta(days=day_offset)

    hour, minute = 18, 0
    m_time = re.search(r"(\d{1,2}):(\d{2})", low)
    if m_time:
        hh, mm = int(m_time.group(1)), int(m_time.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            hour, minute = hh, mm
    else:
        m_hr = re.search(r"(?:в|к|до)\s+(\d{1,2})\b", low)
        if m_hr:
            hh = int(m_hr.group(1))
            if 0 <= hh <= 23:
                hour, minute = hh, 0

    candidate = datetime(
        target_date.year, target_date.month, target_date.day, hour, minute, tzinfo=tz
    )
    if candidate < now and day_offset == 0:
        candidate += timedelta(days=1)
    return candidate


_TRIVIAL_CHAT_RE = re.compile(
    r"^(?:привет|здравствуй(?:те)?|хай|салют|с[әа]лем|hello|hi|спасибо|благодарю|ок|ладно|понял|понятно|круто|супер|класс|хорошо|давай|ясно|как\s+дела|что\s+ты\s+умеешь|помощь|help)\b[?!.,\s]*$",
    re.IGNORECASE,
)


def _should_fetch_web_grounding(query: str) -> bool:
    clean = str(query or "").strip()
    if len(clean) < 10 or _TRIVIAL_CHAT_RE.match(clean):
        return False
    low = clean.lower()
    if "?" in clean:
        return True
    return any(
        kw in low
        for kw in (
            "кто такой",
            "кто такая",
            "кто открыл",
            "кто изобр",
            "что такое",
            "что означает",
            "когда ",
            "в каком году",
            "почему ",
            "зачем ",
            "как работает",
            "как устроен",
            "как происходит",
            "в чём разница",
            "в чем разница",
            "чем отличается",
            "какие причины",
            "какие последствия",
            "расскажи про",
            "объясни",
            "столица",
            "закон ",
            "теорем",
            "формул",
            "принцип ",
            "эффект ",
            "определени",
            "факты ",
            "актуальн",
            "процесс ",
            "цикл ",
            "истори",
            "климат",
            "фотосинтез",
        )
    )


async def _fetch_fast_wiki_grounding(query: str) -> str:
    """Backward-compatible wrapper returning plain factual grounding text."""
    text, _ = await _fetch_fast_web_grounding(query)
    return text


async def _fetch_fast_web_grounding(
    query: str, language: str = "ru"
) -> tuple[str, list[dict[str, str]]]:
    """Multi-source factual web grounding (Wikipedia + OpenAlex + arXiv + keyed search) for chat."""
    if os.getenv("KNOWLY_OFFLINE") == "1":
        return "", []
    clean = str(query or "").strip()
    if not _should_fetch_web_grounding(clean):
        return "", []

    try:
        from app.media_orchestrator import search_educational_web

        hits = await asyncio.wait_for(
            search_educational_web(clean, language=language, max_results=3),
            timeout=3.2,
        )
        if not hits:
            return "", []
        lines: list[str] = [
            "Проверенные источники для ответа (ссылайся в тексте как [1], [2] рядом с фактами):"
        ]
        src_refs: list[dict[str, str]] = []
        for idx, s in enumerate(hits, 1):
            lines.append(f"[{idx}] {s.title} ({s.domain}): {s.snippet[:320]}")
            src_refs.append({"title": s.title[:65], "url": s.url, "domain": s.domain})
        return "\n".join(lines), src_refs
    except Exception:
        return "", []


async def _fast_chat_reply_rich(
    text: str,
    recent_context: str = "",
    messages: list[dict[str, str]] | None = None,
    user_id: str = "",
) -> tuple[str, list[dict[str, str]]]:
    """Generates a grounded academic chat reply with clickable citations and structured sources."""
    try:
        from app.ai_router import FreeAIRouter
        from app.handbook_i18n import detect_document_language
        from app.session_context import (
            get_conversation_messages_for_llm,
            get_session_summary_for_llm,
            get_user_session,
        )

        router = FreeAIRouter()
        eff_context = recent_context
        eff_messages = messages
        lang = detect_document_language(text)
        if user_id:
            session = get_user_session(user_id)
            if (
                lang == "ru"
                and session.user_profile
                and session.user_profile.preferred_language in ("kz", "en")
            ):
                lang = session.user_profile.preferred_language
            if not eff_context:
                eff_context = get_session_summary_for_llm(user_id, include_turns=False)
            if eff_messages is None:
                eff_messages = get_conversation_messages_for_llm(user_id, limit=8)

        grounding_text, grounding_sources = await _fetch_fast_web_grounding(text, language=lang)

        sys_prompt = (
            "Ты Knowly — толковый учебный напарник, а не сухой бот.\n"
            "Отвечай на языке пользователя (русский, казахский или английский) сразу по сути, без шаблонных вступлений вроде «Привет! Я Knowly» или «Я понял ваш запрос».\n"
            "Опирайся на <working_memory>, историю диалога и профиль ученика. Если не хватает одного критичного параметра — задай максимум 1 короткий вопрос.\n"
            "Если ниже переданы проверенные источники [1], [2] — встраивай ссылки [1], [2] в утверждения ответа и НЕ придумывай несуществующие URL.\n"
            "ПРАВИЛА ОФОРМЛЕНИЯ ТЕКСТА И ФОРМУЛ ДЛЯ TELEGRAM:\n"
            "• **Жирный шрифт** для названий законов, определений и акцентов.\n"
            "• _Курсив_ для физического смысла, условий и пояснений (например: _где v = 0 на вершине_).\n"
            "• Моноширинный шрифт (обратные кавычки `...`) для всех формул: `v² = v₀² - 2gh`, `h = v₀² / (2g) ≈ 20,4 м`.\n"
            "• Итоговый результат выделяй: **🎯 Ответ:** `h ≈ 20,4 м`.\n"
            "• Используй символы: ², ³, √, ≈, ·, ±, °, ₀, ₁, ₂, ½, Δ, π, α, β.\n"
            "• Категорически запрещено писать сырой LaTeX-код (\\frac, \\sqrt, \\approx, $, $$, {, }, \\)."
        )
        if eff_context:
            sys_prompt += f"\n\n{eff_context}"
        if grounding_text:
            sys_prompt += f"\n\n{grounding_text}"

        reply = ""
        try:
            reply = await asyncio.wait_for(
                router.chat_or_code(
                    text,
                    system_prompt=sys_prompt,
                    temperature=0.3,
                    role="fast_nlu",
                    messages=eff_messages,
                ),
                timeout=8.0,
            )
        except Exception as fast_err:
            _log.debug("fast_nlu chat fallback to reasoning_code: %s", fast_err)
            reply = await asyncio.wait_for(
                router.chat_or_code(
                    text,
                    system_prompt=sys_prompt,
                    temperature=0.3,
                    role="reasoning_code",
                    messages=eff_messages,
                ),
                timeout=8.0,
            )
        if reply and reply.strip():
            from app.telegram_format import _math

            formatted = _math(reply.strip())
            if grounding_sources:
                src_lines = [
                    f"• [{idx}] [{s['title']}]({s['url']}) — _{s['domain']}_"
                    for idx, s in enumerate(grounding_sources[:3], 1)
                ]
                formatted += "\n\n🔗 **Источники:**\n" + "\n".join(src_lines)
            return formatted, grounding_sources
    except Exception as exc:
        _log.debug("Fast chat LLM fallback triggered: %s", exc)

    from app.nlu_router import detect_user_language

    fallback_lang = detect_user_language(text)
    if fallback_lang == "kk":
        return "Қысқаша сұрағыңды немесе тапсырмаңды жаз — бірге талдап, жоспарлайық.", []
    if fallback_lang == "en":
        return "Tell me what topic, task, or chat you want to work on and I'll handle it.", []
    return "Напиши тему, задачу или вопрос — разберёмся и спланируем.", []


async def _fast_chat_reply(
    text: str,
    recent_context: str = "",
    messages: list[dict[str, str]] | None = None,
    user_id: str = "",
) -> str:
    """Backward-compatible wrapper returning formatted chat reply string."""
    reply_text, _ = await _fast_chat_reply_rich(
        text=text,
        recent_context=recent_context,
        messages=messages,
        user_id=user_id,
    )
    return reply_text


def build_chat_followup_markup(
    topic: str = "",
    *,
    include_visual: bool = True,
    include_video: bool = True,
    include_quiz: bool = True,
) -> dict[str, Any]:
    """Builds compact contextual quick-action buttons below substantive chat replies."""
    from app.telegram_ui import button, inline

    rows: list[list[dict[str, str]]] = [
        [button("📄 Конспект (PDF)", "cq:pdf"), button("📊 Презентация 16:9", "cq:pptx")]
    ]
    row2: list[dict[str, str]] = []
    if include_visual:
        row2.append(button("🖼 Схема / фото", "cq:visual"))
    if include_video:
        row2.append(button("🎬 Видеоурок", "cq:video"))
    if row2:
        rows.append(row2)
    if include_quiz:
        rows.append([button("🧠 Мини-тест по теме", "cq:quiz")])
    return inline(*rows)


def resolve_chat_quick_prompt(user_id: str, action_key: str) -> tuple[str | None, str]:
    """Resolves a quick-action button click into a focused follow-up prompt using session memory."""
    from app.session_context import (
        _extract_topic_candidate_from_turn,
        get_user_session,
        is_placeholder_topic,
    )

    session = get_user_session(user_id)
    topic = str(session.user_profile.current_focus_topic or "").strip()
    if not topic or is_placeholder_topic(topic):
        for turn in reversed(session.recent_turns):
            t_top = str(turn.get("topic") or "").strip()
            if t_top and not is_placeholder_topic(t_top):
                topic = t_top
                break
            if turn.get("role") == "user":
                cand = _extract_topic_candidate_from_turn(str(turn.get("text") or ""))
                if cand:
                    topic = cand
                    break

    if (
        not topic
        and session.active_document
        and not is_placeholder_topic(session.active_document.topic)
    ):
        topic = session.active_document.topic
    if not topic and session.uploaded_files:
        uf = session.uploaded_files[-1]
        topic = re.sub(r"[_-]+", " ", os.path.splitext(uf.filename)[0]).strip() or uf.filename

    clean_key = (action_key or "").strip().lower()
    if not topic:
        return None, ""

    prompts = {
        "pdf": f"Сделай подробный конспект по теме «{topic}» в формате pdf",
        "pptx": f"Сделай презентацию по теме «{topic}» в формате pptx",
        "visual": f"Покажи наглядную схему по теме «{topic}»",
        "video": f"Найди видеоурок по теме «{topic}»",
        "genvideo": f"Сделай короткое обучающее видео по теме «{topic}»",
        "quiz": f"Задай 3 вопроса для самопроверки с ответами в конце по теме «{topic}»",
    }
    return prompts.get(clean_key), topic


def _handle_memory_or_context_command(user_id: str, clean_text: str) -> OrchestratorResult | None:
    """Handles explicit memory inspection, saving, and context-reset directives."""
    from app.session_context import (
        clear_conversation_context,
        extract_and_update_user_memory,
        format_user_memory_summary,
    )

    low = clean_text.lower().strip()
    if re.match(
        r"^(?:/memory|/память|что\s+ты(?:\s+обо\s+мне)?\s+помнишь|что\s+в\s+(?:моей\s+)?памяти|покажи\s+память|что\s+ты\s+запомнил)\b[?!.]*$",
        low,
    ):
        return OrchestratorResult(
            text=format_user_memory_summary(user_id),
            action_type="memory_info",
        )

    if re.match(
        r"^(?:/clear_context|/clear|/reset_context|(?:очисти|сбрось|забудь)\s+(?:контекст|диалог|историю|память|вс[её])(?:\s+полностью)?|новая\s+тема|начн[её]м\s+с\s+нуля)\b[?!.]*$",
        low,
    ):
        wipe_facts = any(w in low for w in ("полностью", "память", "профиль", "забудь вс", "факты"))
        clear_conversation_context(user_id, clear_facts=wipe_facts)
        msg = (
            "🧹 Контекст диалога и сохранённые факты профиля полностью очищены."
            if wipe_facts
            else "🧹 Контекст текущего диалога сброшен. Готов к новой теме! (Профиль учёбы сохранён.)"
        )
        return OrchestratorResult(
            text=msg, action_type="memory_clear", metadata={"wiped_facts": wipe_facts}
        )

    if re.match(r"^(?:пожалуйста\s+)?(?:запомни|учти|сохрани(?:\s+в\s+памяти)?)\b", low):
        saved = extract_and_update_user_memory(user_id, clean_text)
        if saved:
            return OrchestratorResult(
                text="🧠 Запомнил и учту в дальнейших ответах и конспектах:\n"
                + "\n".join(f"• {item}" for item in saved),
                action_type="memory_save",
                metadata={"saved": saved},
            )
    return None


def _finalize_turn_memory(
    user_id: str,
    user_text: str,
    result: OrchestratorResult,
) -> OrchestratorResult:
    """Records both user turn and assistant reply into durable session memory."""
    if not user_text or result.action_type in ("memory_clear",):
        return result
    from app.session_context import record_conversation_turn

    meta = result.metadata or {}
    turn_topic = str(meta.get("topic") or meta.get("title") or meta.get("entity") or "").strip()
    if turn_topic.lower() in ("общее", "учебная тема", "general"):
        turn_topic = ""
    try:
        record_conversation_turn(
            user_id,
            "user",
            user_text,
            topic=turn_topic,
            action_type=result.action_type,
        )
        if result.text:
            record_conversation_turn(
                user_id,
                "assistant",
                result.text,
                topic=turn_topic,
                action_type=result.action_type,
            )
    except Exception as exc:
        _log.debug("Turn memory persistence skipped: %s", exc)
    return result


_PROPOSAL_YES_RE = re.compile(
    r"^(?:да|ок|ага|подтверждаю|подтвердить|согласен|иә|жарайды|yes|ok|confirm|apply)[.!?\s]*$",
    re.IGNORECASE,
)
_PROPOSAL_NO_RE = re.compile(
    r"^(?:нет|отмена|отклони|не\s+надо|жоқ|керек\s+емес|no|cancel|reject)[.!?\s]*$",
    re.IGNORECASE,
)


def _apply_draft_text_edit(old_text: str, new_text: str, edit_fragment: str) -> str:
    if new_text:
        return new_text.strip()[:4000]
    frag = str(edit_fragment or "").strip()
    if not frag:
        return old_text
    base = str(old_text or "").strip()
    # Replace time-of-day/hour tokens cleanly when user specifies a time adjustment
    if re.search(
        r"\b(?:час\w*|вечер\w*|утр\w*|обед\w*|позже|\d{1,2}[:.]\d{2})\b", frag, re.IGNORECASE
    ):
        replaced, count = re.subn(
            r"\b(?:вечером|утром|днём|днем|после\s+обеда|позже|в\s+\d{1,2}(?::\d{2})?|на\s+[\w\s]+?час\w*)\b",
            f"в {frag}" if not frag.lower().startswith(("в ", "на ", "at ")) else frag,
            base,
            count=1,
            flags=re.IGNORECASE,
        )
        if count > 0:
            return replaced.strip()[:4000]
    return f"{base} ({frag})" if base else frag


def _find_chat_permission_for_user(
    c, user_id: str, *, chat_id: str | None = None, chat_query: str = ""
) -> dict[str, Any] | None:
    from app.chat_access_control import list_chat_permissions

    perms = list_chat_permissions(user_id, c=c)
    if not perms:
        return None
    if chat_id:
        for p in perms:
            if str(p.get("chat_id")) == str(chat_id):
                return p
    q = str(chat_query or "").strip().lower()
    if q:
        for p in perms:
            title = str(p.get("chat_title") or "").lower()
            if q in title or any(tok in title for tok in q.split() if len(tok) >= 3):
                return p
    if not chat_id and not q and len(perms) == 1:
        return perms[0]
    return None


async def _dispatch_chat_moderation(
    user_id: str,
    clean_text: str,
    slots: dict[str, Any],
    lang: str,
    *,
    needs_clarification: bool = False,
    clarification_question: str = "",
) -> OrchestratorResult:
    from app.chat_access_control import (
        approve_reply_draft,
        create_owner_reply_draft,
        get_isolated_chat_context,
        get_reply_draft,
        reject_reply_draft,
        update_reply_draft_text,
    )
    from app.db import db
    from app.session_context import set_pending_clarification, update_working_memory
    from app.telegram_ui import button, inline

    action = str(slots.get("action") or "")
    target_chat_id = str(slots.get("chat_id") or "").strip() or None
    chat_query = str(slots.get("chat_query") or "").strip()
    draft_id = str(slots.get("draft_id") or "").strip() or None

    if action == "inspect_chat":
        with db(read_only=True) as c:
            perm = _find_chat_permission_for_user(
                c, user_id, chat_id=target_chat_id, chat_query=chat_query
            )
            if not perm:
                return OrchestratorResult(
                    text="Не нашёл подходящий чат. Уточни название чата или открой настройки в `/chats`.",
                    action_type="chat_inspect",
                )
            chat_title = str(perm.get("chat_title") or perm.get("chat_id"))
            if perm.get("chat_mode") == "off":
                return OrchestratorResult(
                    text=(
                        f"Для чата «{chat_title}» сейчас включён режим **Off** — сообщения не читаются и не сохраняются.\n"
                        "Чтобы я мог показывать сводки, переключи режим в `/chats`."
                    ),
                    action_type="chat_inspect",
                    metadata={"chat_id": perm["chat_id"], "blocked_off": True},
                )
            msgs, _origins, notes = get_isolated_chat_context(
                c,
                user_id=user_id,
                chat_id=str(perm["chat_id"]),
                platform=str(perm.get("platform") or "telegram"),
                limit=8,
            )
        update_working_memory(
            user_id,
            active_chat_id=str(perm["chat_id"]),
            active_chat_title=chat_title,
            current_goal="chat_review",
        )
        if not msgs and not notes:
            return OrchestratorResult(
                text=f"В чате «{chat_title}» новых сообщений пока нет.",
                action_type="chat_inspect",
                metadata={"chat_id": perm["chat_id"], "count": 0},
            )
        lines = [f"💬 **Сводка по чату «{chat_title}»:**"]
        for m in msgs[-5:]:
            sender = str(m.get("sender_name") or "Участник")
            txt = str(m.get("text") or "").strip()
            lines.append(f"• {sender}: {txt[:220]}")
        if notes:
            lines.append("\n📌 Заметки этого чата:")
            for n in notes[:3]:
                lines.append(f"• {n.get('name')}: {str(n.get('text') or '')[:140]}")
        return OrchestratorResult(
            text="\n".join(lines),
            action_type="chat_inspect",
            metadata={"chat_id": perm["chat_id"], "count": len(msgs), "topic": chat_title},
        )

    if action == "draft_reply":
        reply_body = str(slots.get("reply_text") or "").strip() or clean_text
        if needs_clarification or (not target_chat_id and not chat_query):
            set_pending_clarification(
                user_id,
                {
                    "intent": "nlu",
                    "kind": "chat_moderation_or_reply",
                    "slot": "target_chat",
                    "reply_text": reply_body,
                },
            )
            return OrchestratorResult(
                text=clarification_question or "В какой чат отправить ответ?",
                action_type="clarify_chat",
                metadata={"slot": "target_chat"},
            )
        with db(read_only=True) as c:
            perm = _find_chat_permission_for_user(
                c, user_id, chat_id=target_chat_id, chat_query=chat_query
            )
        if not perm:
            return OrchestratorResult(
                text="Не нашёл такой чат в подключённых. Проверь название в `/chats`.",
                action_type="chat_draft",
            )
        chat_title = str(perm.get("chat_title") or perm["chat_id"])
        mode = str(perm.get("chat_mode") or "off")
        if mode in ("off", "read_only"):
            return OrchestratorResult(
                text=(
                    f"В чате «{chat_title}» сейчас режим **{mode}** — отправка ответов и черновиков отключена.\n"
                    "Переключи режим на `Draft & Approve` в `/chats`, если хочешь готовить ответы."
                ),
                action_type="chat_draft",
                metadata={"chat_id": perm["chat_id"], "blocked_mode": mode},
            )
        draft = create_owner_reply_draft(
            user_id,
            str(perm["chat_id"]),
            reply_body,
            platform=str(perm.get("platform") or "telegram"),
            trigger_text=clean_text,
        )
        if not draft:
            return OrchestratorResult(
                text="Не удалось подготовить черновик ответа.",
                action_type="chat_draft",
            )
        update_working_memory(
            user_id,
            active_chat_id=str(perm["chat_id"]),
            active_chat_title=chat_title,
            active_draft_id=str(draft["id"]),
            current_goal="chat_draft",
        )
        kb = inline(
            [
                button("✅ Отправить", f"chatdraft:approve:{draft['id']}"),
                button("✖️ Отменить", f"chatdraft:reject:{draft['id']}"),
            ]
        )
        return OrchestratorResult(
            text=(
                f"✉️ Черновик ответа в «{chat_title}»:\n"
                f"«{draft['draft_text']}»\n\n"
                "Отправлять или подправить текст?"
            ),
            reply_markup=kb,
            action_type="chat_draft",
            metadata={"draft_id": draft["id"], "chat_id": perm["chat_id"], "status": "pending"},
        )

    if action in ("edit_draft", "edit_and_send_draft"):
        if not draft_id:
            return OrchestratorResult(
                text="Активного черновика для правки нет.", action_type="chat_draft"
            )
        existing = get_reply_draft(user_id, draft_id)
        if not existing or existing.get("status") not in ("pending", "editing"):
            update_working_memory(user_id, active_draft_id=None)
            return OrchestratorResult(
                text="Этот черновик уже отправлен или отменён.", action_type="chat_draft"
            )
        new_full = str(slots.get("new_text") or "").strip()
        edit_frag = str(slots.get("edit_fragment") or "").strip()
        updated_text = _apply_draft_text_edit(
            str(existing.get("draft_text") or ""), new_full, edit_frag
        )
        edited = update_reply_draft_text(user_id, draft_id, updated_text)
        if not edited:
            return OrchestratorResult(
                text="Не удалось обновить черновик.", action_type="chat_draft"
            )
        if action == "edit_and_send_draft":
            approved = approve_reply_draft(user_id, draft_id)
            if not approved:
                return OrchestratorResult(
                    text="Черновик обновлён, но отправка заблокирована настройками чата.",
                    action_type="chat_draft",
                )
            update_working_memory(user_id, active_draft_id=None, current_goal=None)
            return OrchestratorResult(
                text=f"✅ Отправил в «{approved.get('chat_title') or approved['chat_id']}»: «{approved['draft_text']}»",
                action_type="chat_draft_sent",
                metadata={
                    "draft_id": draft_id,
                    "send_to_chat": {
                        "chat_id": approved["chat_id"],
                        "chat_title": approved.get("chat_title") or "",
                        "draft_id": draft_id,
                        "text": approved["draft_text"],
                        "platform": approved.get("platform") or "telegram",
                    },
                },
            )
        kb = inline(
            [
                button("✅ Отправить", f"chatdraft:approve:{draft_id}"),
                button("✖️ Отменить", f"chatdraft:reject:{draft_id}"),
            ]
        )
        return OrchestratorResult(
            text=f"✏️ Обновил черновик для «{edited.get('chat_title') or edited['chat_id']}»:\n«{edited['draft_text']}»\n\nОтправлять?",
            reply_markup=kb,
            action_type="chat_draft",
            metadata={"draft_id": draft_id, "chat_id": edited["chat_id"], "status": "pending"},
        )

    if action == "approve_draft":
        if not draft_id:
            return OrchestratorResult(
                text="Нет ожидающего черновика для отправки.", action_type="chat_draft"
            )
        approved = approve_reply_draft(user_id, draft_id)
        if not approved:
            return OrchestratorResult(
                text="Черновик не найден или чат отключён.", action_type="chat_draft"
            )
        update_working_memory(user_id, active_draft_id=None, current_goal=None)
        return OrchestratorResult(
            text=f"✅ Отправил в «{approved.get('chat_title') or approved['chat_id']}»: «{approved['draft_text']}»",
            action_type="chat_draft_sent",
            metadata={
                "draft_id": draft_id,
                "send_to_chat": {
                    "chat_id": approved["chat_id"],
                    "chat_title": approved.get("chat_title") or "",
                    "draft_id": draft_id,
                    "text": approved["draft_text"],
                    "platform": approved.get("platform") or "telegram",
                },
            },
        )

    if action == "reject_draft":
        if not draft_id:
            return OrchestratorResult(
                text="Нет активного черновика для отмены.", action_type="chat_draft"
            )
        rejected = reject_reply_draft(user_id, draft_id)
        update_working_memory(user_id, active_draft_id=None, current_goal=None)
        if not rejected:
            return OrchestratorResult(text="Черновик уже был закрыт.", action_type="chat_draft")
        return OrchestratorResult(
            text="👌 Отменил отправку черновика.",
            action_type="chat_draft_rejected",
            metadata={"draft_id": draft_id},
        )

    return OrchestratorResult(
        text="Не понял действие с чатом — уточни, пожалуйста.", action_type="chat_draft"
    )


async def _dispatch_reschedule_or_plan(
    user_id: str,
    clean_text: str,
    slots: dict[str, Any],
    *,
    needs_clarification: bool = False,
    clarification_question: str = "",
    clarification_slot: str = "",
) -> OrchestratorResult:
    from app.session_context import set_pending_clarification, update_working_memory

    action = str(slots.get("action") or "postpone_task")
    if needs_clarification:
        set_pending_clarification(
            user_id,
            {
                "intent": "nlu",
                "kind": "reschedule_or_plan",
                "slot": clarification_slot or "deadline",
                "action": action,
                "task_id": slots.get("task_id"),
                "task_title": slots.get("task_title"),
                "subject": slots.get("subject"),
            },
        )
        return OrchestratorResult(
            text=clarification_question or "На какой день и время перенести?",
            action_type="clarify_deadline",
            metadata={"slot": clarification_slot or "deadline"},
        )

    if action == "plan_prep":
        from app import provenance
        from app.db import db

        ref_task_id = str(slots.get("task_id") or "").strip()
        if ref_task_id:
            with db(read_only=True) as c:
                origins = provenance.origins_for(c, user_id, "task", ref_task_id)
                if origins and not provenance.allowed(c, user_id, origins):
                    return OrchestratorResult(
                        text="🔒 Источник исходной задачи отозван или удалён — планирование по ней заблокировано.",
                        action_type="reschedule_blocked",
                        metadata={"provenance_blocked": True},
                    )
        ref_title = str(slots.get("task_title") or "").strip()
        subj = str(slots.get("subject") or "").strip() or "Общее"
        prep_title = (
            f"Подготовка: {ref_title}"
            if ref_title
            else (f"Подготовка по предмету {subj}" if subj != "Общее" else clean_text[:90])
        )
        res = await StageTaskProposalTool().execute(
            {
                "title": prep_title[:100],
                "subject": subj,
                "duration_minutes": 45,
                "deadline": str(slots.get("new_deadline") or "завтра в 19:00"),
            },
            user_id=user_id,
        )
        prop_id = (res.metadata or {}).get("proposal_id")
        update_working_memory(
            user_id,
            active_proposal_id=prop_id,
            active_subject=subj if subj != "Общее" else None,
            current_goal="plan_prep",
        )
        return OrchestratorResult(
            text=res.output,
            reply_markup=res.reply_markup,
            action_type="create_task",
            metadata=res.metadata,
        )

    res = await ManageTasksTool().execute(
        {
            "operation": "postpone",
            "task_id": str(slots.get("task_id") or ""),
            "query": str(slots.get("query") or ""),
            "new_deadline": str(slots.get("new_deadline") or ""),
        },
        user_id=user_id,
    )
    return OrchestratorResult(
        text=res.output,
        reply_markup=res.reply_markup,
        action_type="manage_tasks",
        metadata=res.metadata,
    )


async def _dispatch_manage_tasks(
    user_id: str,
    clean_text: str,
    slots: dict[str, Any],
    *,
    needs_clarification: bool = False,
    clarification_question: str = "",
) -> OrchestratorResult:
    from app.session_context import set_pending_clarification, update_working_memory

    action = str(slots.get("action") or "list")
    if action == "create_task":
        title = str(slots.get("title") or clean_text).strip()[:120]
        subj = str(slots.get("subject") or "Общее").strip()[:60]
        deadline_val = str(slots.get("deadline") or "").strip()
        if needs_clarification or not deadline_val:
            set_pending_clarification(
                user_id,
                {
                    "intent": "nlu",
                    "kind": "create_task",
                    "slot": "deadline",
                    "title": title,
                    "subject": subj,
                },
            )
            update_working_memory(
                user_id,
                active_task_title=title,
                active_subject=subj if subj != "Общее" else None,
                current_goal="create_task",
            )
            return OrchestratorResult(
                text=clarification_question or "На какой день и время поставить дедлайн?",
                action_type="clarify_deadline",
                metadata={"slot": "deadline", "title": title, "subject": subj},
            )
        res = await StageTaskProposalTool().execute(
            {"title": title, "subject": subj, "duration_minutes": 45, "deadline": deadline_val},
            user_id=user_id,
        )
        prop_id = (res.metadata or {}).get("proposal_id")
        update_working_memory(
            user_id,
            active_task_title=title,
            active_proposal_id=prop_id,
            active_subject=subj if subj != "Общее" else None,
            current_goal="create_task",
        )
        return OrchestratorResult(
            text=res.output,
            reply_markup=res.reply_markup,
            action_type="create_task",
            metadata=res.metadata,
        )

    res = await ManageTasksTool().execute(
        {
            "operation": action if action in ("list", "complete", "postpone") else "list",
            "task_id": str(slots.get("task_id") or ""),
            "subject": str(slots.get("subject") or ""),
            "query": str(slots.get("query") or ""),
        },
        user_id=user_id,
    )
    return OrchestratorResult(
        text=res.output,
        reply_markup=res.reply_markup,
        action_type="manage_tasks",
        metadata=res.metadata,
    )


async def process_user_request(
    text: str,
    user_id: str,
    channel: str = "telegram",
    session_ctx: dict[str, Any] | None = None,
    preclassified: StructuredIntent | None = None,
    on_status: Any = None,
) -> OrchestratorResult:
    """Unified Tiered Orchestrator entrypoint for Telegram and REST API."""
    clean_text = (text or "").strip()
    if not clean_text:
        return OrchestratorResult(
            text="Отправьте вопрос, задачу или тему для разбора.",
            action_type="chat",
        )
    res = await _process_user_request_inner(
        clean_text=clean_text,
        user_id=user_id,
        channel=channel,
        session_ctx=session_ctx,
        preclassified=preclassified,
        on_status=on_status,
    )
    return _finalize_turn_memory(user_id=user_id, user_text=clean_text, result=res)


async def _process_user_request_inner(
    clean_text: str,
    user_id: str,
    channel: str = "telegram",
    session_ctx: dict[str, Any] | None = None,
    preclassified: StructuredIntent | None = None,
    on_status: Any = None,
) -> OrchestratorResult:
    from app.nlu_router import aparse_intent_with_nlu
    from app.session_context import (
        consume_pending_clarification,
        extract_and_update_user_memory,
        get_conversation_messages_for_llm,
        get_pending_clarification,
        get_working_memory,
        set_pending_clarification,
        update_working_memory,
    )

    mem_cmd_res = _handle_memory_or_context_command(user_id, clean_text)
    if mem_cmd_res is not None:
        return mem_cmd_res

    extract_and_update_user_memory(user_id, clean_text)
    wm = get_working_memory(user_id)

    # 0. Fast-path confirmation / rejection for an active staged proposal in WorkingMemory
    if preclassified is None and wm.active_proposal_id:
        is_yes = bool(_PROPOSAL_YES_RE.match(clean_text))
        is_no = bool(_PROPOSAL_NO_RE.match(clean_text))
        if (is_yes or is_no) and not wm.active_draft_id:
            from app import provenance
            from app.db import db

            prop_id = wm.active_proposal_id
            with db(write=True) as c:
                if is_yes:
                    try:
                        applied = apply_staged_proposal(c, user_id, prop_id)
                        update_working_memory(user_id, active_proposal_id=None)
                        if applied:
                            return OrchestratorResult(
                                text=str(applied.get("text") or "✅ Подтверждено."),
                                action_type="proposal_applied",
                                metadata=applied,
                            )
                    except provenance.ProvenanceBlockedError:
                        update_working_memory(user_id, active_proposal_id=None)
                        return OrchestratorResult(
                            text="🔒 Источник задачи отозван или удалён — изменение заблокировано.",
                            action_type="proposal_blocked",
                            metadata={"provenance_blocked": True},
                        )
                else:
                    rejected = reject_staged_proposal(c, user_id, prop_id)
                    update_working_memory(user_id, active_proposal_id=None)
                    if rejected:
                        return OrchestratorResult(
                            text=str(rejected.get("text") or "👌 Предложение отклонено."),
                            action_type="proposal_rejected",
                            metadata=rejected,
                        )

    # 0. Active Socratic Tutoring Fast-Path (<50ms) with Smart Escape
    soc_state = get_socratic_state(user_id)
    if soc_state and soc_state.is_active:
        if _is_explicit_escape_from_socratic(clean_text):
            reset_socratic_state(user_id)
        elif preclassified is None:
            from app.socratic_tutor import handle_socratic_turn

            socr = handle_socratic_turn(
                user_id=user_id,
                user_text=clean_text,
                subject=soc_state.subject or "Физика",
            )
            return OrchestratorResult(
                text=socr["text"],
                reply_markup=socr.get("reply_markup"),
                action_type="socratic_step",
                metadata={
                    "step": socr.get("step"),
                    "status": socr.get("status"),
                    "channel": channel,
                },
            )

    active_vis_dict = _active_visual_to_dict(user_id)
    recent_summary = get_session_summary_for_llm(user_id, include_turns=True)
    if session_ctx and session_ctx.get("recent_context"):
        recent_summary = f"{recent_summary}\n{session_ctx['recent_context']}".strip()

    # 0.4 Active Product Launch Video Intake Session Gate (analyze -> clarify -> approve -> render)
    if preclassified is None:
        from app.video_agent.intake import (
            has_active_intake_session,
            mark_session_done,
            process_intake_message,
        )
        from app.video_agent.schemas import IntakeSessionState

        if has_active_intake_session(user_id):
            recent_atts = _collect_recent_video_attachments(user_id)
            intake_res = await process_intake_message(
                user_id, clean_text, attachments=recent_atts or None
            )
            if intake_res.should_render:
                from app.video_agent.pipeline import render_product_launch_video

                report, spec, mp4_bytes = await render_product_launch_video(
                    intake_res.brief,
                    plan=intake_res.plan,
                    user_id=user_id,
                    on_status=on_status,
                )
                mark_session_done(user_id)
                return _build_launch_video_result(user_id, report, spec, mp4_bytes)
            if intake_res.state == IntakeSessionState.DONE:
                return OrchestratorResult(
                    text=intake_res.reply_text,
                    action_type="clarify_cancelled",
                    metadata={"parse_mode": "HTML"},
                )
            from app.telegram_ui import button, inline

            kb = (
                inline(
                    [
                        button("🚀 Запустить рендер", "video_intake_approve"),
                        button("✖️ Отмена / заново", "video_intake_cancel"),
                    ]
                )
                if intake_res.state == IntakeSessionState.AWAITING_PLAN_APPROVAL
                else inline([button("✖️ Отмена / заново", "video_intake_cancel")])
            )
            return OrchestratorResult(
                text=intake_res.reply_text,
                reply_markup=kb,
                action_type="video_intake",
                metadata={
                    "state": intake_res.state.value,
                    "session_id": intake_res.session_id,
                    "parse_mode": "HTML",
                },
            )

    # 0.45 Single-Scene Post-Edit on last rendered launch video
    if preclassified is None:
        from app.video_agent.intake import (
            get_last_rendered_video,
            parse_video_scene_patch_request,
        )

        last_render = get_last_rendered_video(user_id)
        manifest_str = str((last_render or {}).get("manifest_path") or "")
        if last_render and manifest_str and Path(manifest_str).is_file():
            max_sc = max(1, len(last_render.get("scenes") or []) or 12)
            patch_req = parse_video_scene_patch_request(clean_text, max_scenes=max_sc)
            if patch_req is not None:
                from app.video_agent.pipeline import patch_rendered_video_scene
                from app.video_agent.schemas import VideoTimelineSpec

                rep, mp4_bytes = await patch_rendered_video_scene(
                    Path(manifest_str),
                    patch_req.scene_index,
                    new_headline=patch_req.new_headline,
                    new_subline=patch_req.new_subline,
                    new_broll_query=patch_req.new_broll_query,
                    on_status=on_status,
                )
                dummy_spec = VideoTimelineSpec(
                    jobId=rep.job_id,
                    productName=str(last_render.get("product_name") or "Product"),
                    aspectRatio=str(last_render.get("aspect_ratio") or "16:9"),
                    scenes=[],
                )
                return _build_launch_video_result(
                    user_id,
                    rep,
                    dummy_spec,
                    mp4_bytes,
                    edited_scene_index=patch_req.scene_index,
                )

    # 0.5 Pending Clarification Slot & Hybrid NLU Router
    if preclassified is None:
        pending = get_pending_clarification(user_id)
        if pending and pending.get("intent") in ("study_artifact", "generate_video"):
            pend_intent = str(pending.get("intent") or "study_artifact")
            low_p = clean_text.lower()
            if any(w in low_p for w in ("отмена", "отмени", "не надо", "отбой", "cancel")):
                consume_pending_clarification(user_id)
                return OrchestratorResult(
                    text="Ок, отменил создание материала.",
                    action_type="clarify_cancelled",
                )
            det_follow = await classify_intent_fast(
                clean_text, recent_context=recent_summary, active_visual=active_vis_dict
            )
            if (
                det_follow.intent in (IntentType.CHAT, IntentType.SOCRATIC_STEP)
                and "?" not in clean_text
                and not any(w in low_p for w in ("реши", "задач", "помоги"))
                and not clean_text.startswith("/")
            ):
                consume_pending_clarification(user_id)
                cleaned_reply_topic = re.sub(
                    r"^(?:по\s+теме|на\s+тему|про|по|о|об)\s+",
                    "",
                    clean_text,
                    flags=re.IGNORECASE,
                ).strip(" :.,;!?")
                resolved_reply = (cleaned_reply_topic or clean_text)[:120]
                if pend_intent == "generate_video":
                    preclassified = StructuredIntent(
                        intent=IntentType.GENERATE_VIDEO,
                        confidence=0.98,
                        attributes={
                            "topic": resolved_reply,
                            "style": pending.get("style"),
                            "aspect_ratio": pending.get("aspect_ratio"),
                            "language": pending.get("language") or "",
                            "raw_query": f"Сделай видео про {clean_text}",
                        },
                        requires_agentic_loop=False,
                    )
                else:
                    pend_fmt = str(pending.get("format") or "pdf")
                    from app.reflex_gate import _detect_subject

                    preclassified = StructuredIntent(
                        intent=IntentType.STUDY_ARTIFACT,
                        confidence=0.98,
                        attributes={
                            "format": pend_fmt,
                            "topic": resolved_reply,
                            "subject": pending.get("subject")
                            or (
                                _detect_subject(clean_text.lower())
                                if _detect_subject(clean_text.lower()) != "Общее"
                                else ""
                            ),
                            "raw_query": f"Сделай {pend_fmt} по теме {clean_text}",
                        },
                        requires_agentic_loop=False,
                    )
            else:
                consume_pending_clarification(user_id)
                preclassified = det_follow

        if preclassified is None:
            det_gate = extract_deterministic_intent(clean_text, recent_summary, active_vis_dict)
            if det_gate.requires_agentic_loop or det_gate.intent in (
                IntentType.COMPLEX_AGENTIC,
                IntentType.EDIT_ARTIFACT,
                IntentType.MODIFY_VISUAL,
                IntentType.WATCH_WEB,
                IntentType.INTEGRATIONS,
            ):
                preclassified = det_gate

        if preclassified is None:
            session_turns = get_user_session(user_id).recent_turns
            nlu_res = await aparse_intent_with_nlu(
                clean_text,
                working_memory=wm,
                recent_turns=session_turns,
            )
            slots = dict(nlu_res.extracted_slots or {})
            if slots.get("clear_pending_clarification"):
                consume_pending_clarification(user_id)
                if slots.get("action") == "cancel_pending":
                    cancel_msgs = {
                        "kk": "Жарайды, тоқтаттым.",
                        "en": "Got it, cancelled.",
                        "ru": "Хорошо, отменил.",
                    }
                    return OrchestratorResult(
                        text=cancel_msgs.get(nlu_res.language, "Хорошо, отменил."),
                        action_type="clarify_cancelled",
                    )

            if nlu_res.primary_intent == "clarification_answer" and pending:
                pend_kind = str(pending.get("kind") or "")
                if nlu_res.needs_clarification:
                    return OrchestratorResult(
                        text=nlu_res.clarification_question or "Уточни, пожалуйста.",
                        action_type="clarify_slot",
                        metadata={"slot": nlu_res.clarification_slot},
                    )
                consume_pending_clarification(user_id)
                if pend_kind == "create_task" and slots.get("deadline"):
                    return await _dispatch_manage_tasks(
                        user_id,
                        clean_text,
                        {
                            "action": "create_task",
                            "title": pending.get("title") or clean_text,
                            "subject": pending.get("subject") or "Общее",
                            "deadline": slots["deadline"],
                        },
                    )
                if pend_kind == "reschedule_or_plan" and (
                    slots.get("new_deadline") or slots.get("deadline")
                ):
                    return await _dispatch_reschedule_or_plan(
                        user_id,
                        clean_text,
                        {
                            "action": pending.get("action") or "postpone_task",
                            "task_id": pending.get("task_id"),
                            "task_title": pending.get("task_title"),
                            "subject": pending.get("subject"),
                            "new_deadline": slots.get("new_deadline") or slots.get("deadline"),
                        },
                    )
                if pend_kind == "chat_moderation_or_reply" and slots.get("chat_query"):
                    return await _dispatch_chat_moderation(
                        user_id,
                        clean_text,
                        {
                            "action": "draft_reply",
                            "chat_query": slots["chat_query"],
                            "reply_text": pending.get("reply_text") or clean_text,
                        },
                        nlu_res.language,
                    )

            if nlu_res.primary_intent == "chat_moderation_or_reply" and nlu_res.confidence >= 0.85:
                return await _dispatch_chat_moderation(
                    user_id,
                    clean_text,
                    slots,
                    nlu_res.language,
                    needs_clarification=nlu_res.needs_clarification,
                    clarification_question=nlu_res.clarification_question,
                )

            if nlu_res.primary_intent == "reschedule_or_plan" and nlu_res.confidence >= 0.85:
                return await _dispatch_reschedule_or_plan(
                    user_id,
                    clean_text,
                    slots,
                    needs_clarification=nlu_res.needs_clarification,
                    clarification_question=nlu_res.clarification_question,
                    clarification_slot=nlu_res.clarification_slot,
                )

            if (
                nlu_res.primary_intent == "manage_tasks"
                and nlu_res.confidence >= 0.85
                and slots.get("action") in ("list", "complete", "create_task")
            ):
                return await _dispatch_manage_tasks(
                    user_id,
                    clean_text,
                    slots,
                    needs_clarification=nlu_res.needs_clarification,
                    clarification_question=nlu_res.clarification_question,
                )

    # 1. Level 1: Reflex Gate (<250ms semantic classification)
    structured = preclassified or await classify_intent_fast(
        clean_text,
        recent_context=recent_summary,
        active_visual=active_vis_dict,
    )

    # Visual modification safeguard: prevent any accidental Chat refusal
    low_text = clean_text.lower()
    if structured.intent == IntentType.CHAT and (
        any(
            w in low_text for w in ("сделай", "перекрась", "поменяй цвет", "измени цвет", "не вижу")
        )
        and any(
            w in low_text
            for w in (
                "красн",
                "син",
                "зелен",
                "желт",
                "черн",
                "бел",
                "сер",
                "голуб",
                "фиолетов",
                "оранжев",
                "цвет",
                "тело",
                "график",
                "поезд",
                "схем",
                "рисунок",
                "фото",
            )
        )
    ):
        structured.intent = IntentType.MODIFY_VISUAL
        structured.is_modification = True

    # 2. Level 2: Complex Multi-Step Agentic Loop (ReAct)
    if structured.requires_agentic_loop or structured.intent == IntentType.COMPLEX_AGENTIC:
        engine = get_default_engine()
        agent_res = await engine.run(
            clean_text,
            user_id=user_id,
            max_steps=3,
            context=recent_summary,
            on_status=on_status,
        )
        if agent_res.photo_bytes:
            record_visual_artifact(
                user_id=user_id,
                visual_type="code",
                title=clean_text[:60],
                topic=clean_text[:60],
                caption=agent_res.text[:120],
            )
        return OrchestratorResult(
            text=agent_res.text,
            reply_markup=agent_res.reply_markup,
            photo_bytes=agent_res.photo_bytes,
            photo_filename=agent_res.photo_filename,
            file_bytes=agent_res.file_bytes,
            filename=agent_res.filename,
            format=agent_res.format,
            action_type="complex_agentic",
            metadata={
                **agent_res.metadata,
                "steps_taken": agent_res.steps_taken,
                "channel": channel,
            },
        )

    # 3. Level 1 Fast-Path Dispatches
    intent = structured.intent

    if intent == IntentType.SOCRATIC_STEP:
        from app.socratic_tutor import handle_socratic_turn

        subj = structured.attributes.get("subject", "Физика")
        socr = handle_socratic_turn(
            user_id=user_id,
            user_text=clean_text,
            subject=subj,
            problem_text=clean_text,
        )
        update_working_memory(user_id, active_subject=subj or None, current_goal="socratic_study")
        return OrchestratorResult(
            text=socr["text"],
            reply_markup=socr.get("reply_markup"),
            action_type="socratic_step",
            metadata={"step": socr.get("step"), "status": socr.get("status")},
        )

    if intent in (IntentType.GENERATE_VISUAL, IntentType.MODIFY_VISUAL):
        from app.infographics import generate_educational_image

        is_mod = intent == IntentType.MODIFY_VISUAL or structured.is_modification
        prev_code = active_vis_dict.get("code", "") if active_vis_dict else ""
        entity = structured.entity or (active_vis_dict.get("entity", "") if active_vis_dict else "")
        topic = (
            (active_vis_dict.get("topic") if (is_mod and active_vis_dict) else None)
            or entity
            or clean_text[:80]
        )
        subject = structured.attributes.get("subject") or (
            active_vis_dict.get("subject", "Физика") if active_vis_dict else "Физика"
        )

        img_bytes, caption, track, code_or_src = await generate_educational_image(
            user_query=clean_text,
            topic=topic,
            subject=subject,
            recent_context=recent_summary,
            previous_code=prev_code,
            is_modification=is_mod,
            user_id=user_id,
        )
        record_visual_artifact(
            user_id=user_id,
            visual_type=track,
            title=f"{topic} ({entity})" if entity and entity not in topic else topic,
            topic=topic,
            subject=subject,
            code=code_or_src if track == "code" else prev_code,
            caption=caption,
        )
        vis_art_id = ""
        vis_ver_num = 1
        try:
            from app import artifact_store

            vis_spec = {
                "title": topic,
                "topic": topic,
                "subject": subject,
                "entity": entity,
                "track": track,
                "code": code_or_src if track == "code" else prev_code,
                "caption": caption,
            }
            existing_vis = (
                artifact_store.get_latest_artifact_for_user(user_id, artifact_type="image")
                if is_mod
                else None
            )
            if existing_vis:
                ver_v = artifact_store.append_version(
                    artifact_id=existing_vis.artifact_id,
                    user_id=user_id,
                    edit_instruction=clean_text,
                    spec=vis_spec,
                    output_bytes=img_bytes,
                    output_filename="diagram.png",
                    output_mime="image/png",
                    metadata={"entity": entity, "track": track},
                )
                vis_art_id = existing_vis.artifact_id
                vis_ver_num = ver_v.version_num
            else:
                art_v = artifact_store.create_artifact(
                    user_id=user_id,
                    artifact_type="image",
                    title=topic,
                    root_prompt=clean_text,
                    spec=vis_spec,
                    output_bytes=img_bytes,
                    output_filename="diagram.png",
                    output_mime="image/png",
                    metadata={"entity": entity, "track": track},
                )
                vis_art_id = art_v.artifact_id
                vis_ver_num = 1
        except Exception:
            pass
        color = structured.attributes.get("color_hex") or structured.attributes.get("color", "")
        action_name = "modify_visual" if is_mod else "generate_visual"
        return OrchestratorResult(
            text=caption,
            photo_bytes=img_bytes,
            photo_filename="diagram.png",
            filename="diagram.png",
            format="img",
            action_type=action_name,
            metadata={
                "entity": entity,
                "color": color,
                "track": track,
                "is_modification": is_mod,
                **({"artifact_id": vis_art_id, "version_num": vis_ver_num} if vis_art_id else {}),
            },
        )

    if intent == IntentType.PLUGIN_INFO:
        from app.universal_plugins import global_plugin_registry

        dash_text = global_plugin_registry.format_plugins_dashboard()
        kb = global_plugin_registry.get_plugins_inline_keyboard()
        return OrchestratorResult(
            text=dash_text,
            reply_markup=kb,
            action_type="plugin_info",
        )

    if intent == IntentType.RESEARCH:
        export_fmt = structured.attributes.get("export_format", "")
        topic_arg = (
            structured.attributes.get("topic") or structured.attributes.get("query") or clean_text
        )
        if on_status:
            try:
                await on_status(f"Провожу глубокое исследование по теме «{topic_arg}»...")
            except Exception:
                pass
        res = await ResearchTopicTool().execute(
            {
                "topic": topic_arg,
                "subject": structured.attributes.get("subject", "Общее"),
                "export_format": export_fmt,
            },
            user_id=user_id,
            on_status=on_status,
        )
        return OrchestratorResult(
            text=res.output,
            reply_markup=res.reply_markup,
            file_bytes=res.file_bytes,
            filename=res.filename,
            format="pdf" if res.file_bytes else "text",
            action_type="research",
            metadata=res.metadata,
        )

    if intent == IntentType.TRAVEL_CHOICE:
        res = await CompareOptionsMCDATool().execute(
            {
                "query": structured.attributes.get("query") or clean_text,
                "category": structured.attributes.get("category", "auto"),
            },
            user_id=user_id,
        )
        return OrchestratorResult(
            text=res.output,
            reply_markup=res.reply_markup,
            file_bytes=res.file_bytes,
            filename=res.filename,
            format="xlsx" if res.file_bytes else "text",
            action_type="travel_choice",
            metadata=res.metadata,
        )

    if intent == IntentType.WATCH_WEB:
        res = await WebWatchTargetTool().execute(
            {
                "url": structured.attributes.get("url", ""),
                "selector": structured.attributes.get("selector", ""),
                "title": structured.attributes.get("title", "Мониторинг страницы"),
            },
            user_id=user_id,
        )
        return OrchestratorResult(
            text=res.output,
            reply_markup=res.reply_markup,
            action_type="watch_web",
            metadata=res.metadata,
        )

    if intent == IntentType.CREATE_TASK:
        title_val = str(structured.attributes.get("title") or clean_text)
        subj_val = str(structured.attributes.get("subject", "Общее"))
        res = await StageTaskProposalTool().execute(
            {
                "title": title_val,
                "subject": subj_val,
                "duration_minutes": structured.attributes.get("duration_minutes", 45),
                "deadline": structured.attributes.get("deadline", "завтра в 18:00"),
            },
            user_id=user_id,
        )
        update_working_memory(
            user_id,
            active_task_title=title_val[:120],
            active_proposal_id=(res.metadata or {}).get("proposal_id"),
            active_subject=subj_val if subj_val != "Общее" else None,
            current_goal="create_task",
        )
        return OrchestratorResult(
            text=res.output,
            reply_markup=res.reply_markup,
            action_type="create_task",
            metadata=res.metadata,
        )

    if intent == IntentType.STUDY_ARTIFACT:
        from app.session_context import resolve_study_artifact_context

        fmt = structured.attributes.get("format", "pdf")
        resolved = resolve_study_artifact_context(
            raw_query=clean_text,
            extracted_topic=str(structured.attributes.get("topic") or ""),
            fmt=fmt,
            user_id=user_id,
            extracted_subject=str(structured.attributes.get("subject") or ""),
        )
        if resolved.get("needs_clarification"):
            if resolved.get("reason") == "missing_file":
                return OrchestratorResult(
                    text=(
                        "📎 Я не вижу загруженного файла в этом чате.\n"
                        "Отправь файл (PDF, DOCX, PPTX, TXT или фото) прямо сюда или напиши тему текстом!"
                    ),
                    action_type="clarify_topic",
                    metadata={"reason": "missing_file", "format": fmt},
                )
            set_pending_clarification(
                user_id,
                {
                    "intent": "study_artifact",
                    "format": fmt,
                    "subject": resolved.get("subject") or "",
                },
            )
            fmt_labels = {
                "pdf": "конспект (PDF)",
                "pptx": "презентацию (PPTX)",
                "docx": "документ (DOCX)",
                "xlsx": "таблицу (XLSX)",
                "html": "веб-конспект (HTML)",
                "audio": "аудио-урок (MP3)",
                "bundle": "учебный комплект (ZIP)",
            }
            fmt_label = fmt_labels.get(fmt, f"материал ({fmt.upper()})")
            from app.telegram_ui import button, inline

            return OrchestratorResult(
                text=(
                    f"📝 **По какой теме сделать {fmt_label}?**\n"
                    "Напиши название темы (и класс при желании), например: *«Термодинамика 10 класс»*, или просто прикрепи файл."
                ),
                reply_markup=inline([button("✖️ Отмена", "clarify_cancel")]),
                action_type="clarify_topic",
                metadata={"reason": "missing_topic", "format": fmt},
            )

        prof = get_user_session(user_id).user_profile
        res = await GenerateStudyArtifactTool().execute(
            {
                "raw_query": clean_text,
                "topic": resolved["topic"],
                "format": fmt,
                "subject": resolved.get("subject") or "",
                "teacher_context": resolved.get("context_notes") or "",
                "user_files": resolved.get("user_files") or None,
                **({"grade": prof.grade} if prof and prof.grade else {}),
            },
            user_id=user_id,
            on_status=on_status,
        )
        update_working_memory(
            user_id,
            active_subject=(resolved.get("subject") or "") or None,
            current_goal="study_artifact",
        )
        return OrchestratorResult(
            text=res.output,
            reply_markup=res.reply_markup,
            file_bytes=res.file_bytes,
            filename=res.filename,
            format=res.metadata.get("format") or fmt,
            action_type="study_artifact",
            metadata=res.metadata,
        )

    if intent == IntentType.MANAGE_TASKS:
        res = await ManageTasksTool().execute(
            {
                "operation": structured.attributes.get("operation", "list"),
                "query": structured.attributes.get("query", ""),
            },
            user_id=user_id,
        )
        return OrchestratorResult(
            text=res.output,
            reply_markup=res.reply_markup,
            action_type="manage_tasks",
            metadata=res.metadata,
        )

    if intent == IntentType.FSRS_REVIEW:
        res = await FsrsReviewTool().execute({}, user_id=user_id)
        return OrchestratorResult(
            text=res.output,
            reply_markup=res.reply_markup,
            action_type="fsrs_review",
            metadata=res.metadata,
        )

    if intent == IntentType.INTEGRATIONS:
        res = await IntegrationsHubTool().execute(
            {
                "target": structured.attributes.get("target", "hub"),
                "action": structured.attributes.get("action", "status"),
            },
            user_id=user_id,
        )
        return OrchestratorResult(
            text=res.output,
            reply_markup=res.reply_markup,
            action_type="integrations",
            metadata=res.metadata,
        )

    if intent == IntentType.PROACTIVE_DIGEST:
        res = await ProactiveDigestTool().execute(
            {"digest_type": structured.attributes.get("digest_type", "morning")},
            user_id=user_id,
        )
        return OrchestratorResult(
            text=res.output,
            reply_markup=res.reply_markup,
            action_type="proactive_digest",
            metadata=res.metadata,
        )

    if intent == IntentType.NEWS_DIGEST:
        res = await CuratedNewsDigestTool().execute(
            {"topic": structured.attributes.get("topic", "")},
            user_id=user_id,
        )
        return OrchestratorResult(
            text=res.output,
            reply_markup=res.reply_markup,
            action_type="news_digest",
            metadata=res.metadata,
        )

    if intent == IntentType.EDIT_ARTIFACT:
        res = await EditArtifactTool().execute(
            {"instruction": clean_text},
            user_id=user_id,
            on_status=on_status,
        )
        return OrchestratorResult(
            text=res.output,
            reply_markup=res.reply_markup,
            file_bytes=res.file_bytes,
            filename=res.filename,
            format=str((res.metadata or {}).get("format") or "text"),
            action_type="edit_artifact",
            metadata=res.metadata,
        )

    if intent == IntentType.GENERATE_VIDEO:
        from app.session_context import resolve_study_artifact_context
        from app.telegram_ui import button, inline

        attrs = structured.attributes or {}
        if attrs.get("style") == "launch_video":
            from app.video_agent.intake import mark_session_done, process_intake_message

            recent_atts = _collect_recent_video_attachments(user_id)
            intake_res = await process_intake_message(
                user_id, clean_text, attachments=recent_atts or None
            )
            if intake_res.should_render:
                from app.video_agent.pipeline import render_product_launch_video

                report, spec, mp4_bytes = await render_product_launch_video(
                    intake_res.brief,
                    plan=intake_res.plan,
                    user_id=user_id,
                    on_status=on_status,
                )
                mark_session_done(user_id)
                return _build_launch_video_result(user_id, report, spec, mp4_bytes)
            kb = (
                inline(
                    [
                        button("🚀 Запустить рендер", "video_intake_approve"),
                        button("✖️ Отмена / заново", "video_intake_cancel"),
                    ]
                )
                if intake_res.state == IntakeSessionState.AWAITING_PLAN_APPROVAL
                else inline([button("✖️ Отмена / заново", "video_intake_cancel")])
            )
            return OrchestratorResult(
                text=intake_res.reply_text,
                reply_markup=kb,
                action_type="video_intake",
                metadata={
                    "state": intake_res.state.value,
                    "session_id": intake_res.session_id,
                    "parse_mode": "HTML",
                },
            )

        raw_vid_topic = str(attrs.get("topic") or "").strip()
        resolved = resolve_study_artifact_context(
            raw_query=clean_text,
            extracted_topic=raw_vid_topic,
            fmt="mp4",
            user_id=user_id,
        )
        if resolved.get("needs_clarification"):
            set_pending_clarification(
                user_id,
                {
                    "intent": "generate_video",
                    "style": attrs.get("style"),
                    "aspect_ratio": attrs.get("aspect_ratio"),
                    "language": attrs.get("language") or "",
                },
            )
            return OrchestratorResult(
                text=(
                    "🎬 **По какой теме сделать видео?**\n"
                    "Напиши тему или идею ролика (например: *«Как работает фотосинтез»* или *«Рекламный Reels для курса Python»*), либо прикрепи файл."
                ),
                reply_markup=inline([button("✖️ Отмена", "clarify_cancel")]),
                action_type="clarify_topic",
                metadata={"reason": "missing_topic", "format": "mp4"},
            )

        prof = get_user_session(user_id).user_profile
        lang = str(
            attrs.get("language")
            or (prof.preferred_language if prof and prof.preferred_language else "")
        )
        video_prompt = str(attrs.get("raw_query") or clean_text)
        res = await GenerateVideoTool().execute(
            {
                "prompt": video_prompt,
                "topic": resolved.get("topic") or raw_vid_topic,
                "style": attrs.get("style"),
                "aspect_ratio": attrs.get("aspect_ratio"),
                "language": lang,
                "quality": "fast",
                "user_files": resolved.get("user_files") or None,
            },
            user_id=user_id,
            on_status=on_status,
        )
        return OrchestratorResult(
            text=res.output,
            reply_markup=res.reply_markup,
            file_bytes=res.file_bytes,
            filename=res.filename,
            format="mp4",
            action_type="generate_video",
            metadata=res.metadata,
        )

    if intent == IntentType.MEDIA_VIDEO:
        from app.session_context import _extract_topic_candidate_from_turn

        prof = get_user_session(user_id).user_profile
        lang = (
            prof.preferred_language
            if prof and prof.preferred_language in ("ru", "kz", "en")
            else "ru"
        )
        vid_topic = (
            structured.attributes.get("topic")
            or _extract_topic_candidate_from_turn(clean_text)
            or clean_text
        )
        res = await SearchEducationalVideosTool().execute(
            {
                "topic": vid_topic,
                "subject": structured.attributes.get("subject", ""),
                "language": lang,
            },
            user_id=user_id,
        )
        kb = res.reply_markup or build_chat_followup_markup(
            vid_topic, include_video=False, include_quiz=False
        )
        return OrchestratorResult(
            text=res.output,
            reply_markup=kb,
            action_type="media_video",
            metadata={**(res.metadata or {}), "topic": vid_topic},
        )

    chat_sources: list[dict[str, str]] = []
    if structured.direct_reply:
        reply_text = structured.direct_reply
    else:
        chat_summary = get_session_summary_for_llm(user_id, include_turns=False)
        if session_ctx and session_ctx.get("recent_context"):
            chat_summary = f"{chat_summary}\n{session_ctx['recent_context']}".strip()
        history_msgs = get_conversation_messages_for_llm(user_id, limit=8)
        reply_text, chat_sources = await _fast_chat_reply_rich(
            clean_text,
            recent_context=chat_summary,
            messages=history_msgs,
            user_id=user_id,
        )

    from app.session_context import _extract_topic_candidate_from_turn

    chat_topic = ""
    if not _TRIVIAL_CHAT_RE.match(clean_text):
        chat_topic = _extract_topic_candidate_from_turn(clean_text)
    if chat_topic and any(
        w in chat_topic.lower() for w in ("вопрос", "самопровер", "тест по теме")
    ):
        chat_topic = str(get_user_session(user_id).user_profile.current_focus_topic or "")

    reply_kb = None
    is_substantive = bool(
        (chat_topic or chat_sources or len(reply_text) >= 150)
        and not _TRIVIAL_CHAT_RE.match(clean_text)
        and not structured.direct_reply
        and "вопрос" not in clean_text.lower()[:30]
    )
    if is_substantive:
        reply_kb = build_chat_followup_markup(chat_topic)

    return OrchestratorResult(
        text=reply_text,
        reply_markup=reply_kb,
        action_type="chat",
        metadata={
            "confidence": structured.confidence,
            "channel": channel,
            **({"topic": chat_topic} if chat_topic else {}),
            **({"sources": chat_sources} if chat_sources else {}),
        },
    )


def apply_staged_proposal(
    c, user_id: str, proposal_id: str, timezone_name: str = "UTC"
) -> dict[str, Any] | None:
    """Atomically verifies ownership, consumes, and applies a Human-in-the-Loop proposal."""
    prop = consume_staged_proposal(c, user_id, proposal_id)
    if not prop:
        return None

    kind = prop.get("kind")
    if kind == "create_task":
        from app import provenance
        from app.models import Task
        from app.service import add_task

        prop_origins = prop.get("context_origins")
        combined_origins: list[dict[str, str]] = []
        if isinstance(prop_origins, list) and prop_origins:
            combined_origins.extend(prop_origins)
        stored_origins = provenance.origins_for(c, user_id, "proposal", proposal_id)
        if stored_origins:
            combined_origins.extend(stored_origins)
        if combined_origins:
            combined_origins = provenance.normalize(combined_origins)
            provenance.require(c, user_id, combined_origins)
        try:
            dur = max(5, min(int(prop.get("duration_minutes", 45) or 45), 480))
        except (TypeError, ValueError):
            dur = 45
        deadline_dt = _parse_deadline_str(str(prop.get("deadline") or ""), timezone_name)
        task_obj = Task(
            title=str(prop.get("title") or "Учебная задача")[:100],
            duration_minutes=dur,
            deadline=deadline_dt.isoformat(),
            subject=str(prop.get("subject") or "Общее")[:60],
            exam_weight=0.0,
        )
        task_id = add_task(c, user_id, task_obj)
        if combined_origins:
            provenance.add_origins(c, user_id, "task", task_id, combined_origins)
        if prop.get("source_chat_id"):
            from app.pilot_telemetry import record_funnel_event

            record_funnel_event(c, user_id, "proposals_confirmed")
        from app.session_context import update_working_memory

        update_working_memory(
            user_id,
            active_task_id=task_id,
            active_task_title=str(prop.get("title") or ""),
            active_proposal_id=None,
            active_subject=str(prop.get("subject") or "") or None,
        )
        return {
            "applied": True,
            "kind": "create_task",
            "task_id": task_id,
            "text": f"✅ Задача «{prop['title']}» подтверждена и добавлена в расписание!",
        }

    if kind == "complete_task":
        from app import provenance
        from app.db import changed, revision
        from app.session_context import update_working_memory

        task_id = str(prop.get("task_id") or "")
        origins = provenance.origins_for(c, user_id, "task", task_id)
        if origins:
            provenance.require(c, user_id, origins)
        row = c.execute(
            "SELECT t.title FROM tasks t JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id "
            "WHERE t.id=? AND t.user_id=?",
            (task_id, user_id),
        ).fetchone()
        if not row:
            return None
        c.execute(
            "INSERT INTO user_state (user_id, revision) VALUES (?, 0) ON CONFLICT(user_id) DO NOTHING",
            (user_id,),
        )
        c.execute(
            "UPDATE task_details SET status='completed' WHERE user_id=? AND task_id=?",
            (user_id, task_id),
        )
        revision(c, user_id)
        changed(c, user_id, "task.completed", task_id)
        update_working_memory(
            user_id,
            active_task_id=task_id,
            active_task_title=str(row["title"]),
            active_proposal_id=None,
        )
        return {
            "applied": True,
            "kind": "complete_task",
            "task_id": task_id,
            "text": f"✅ Задача «{row['title']}» отмечена выполненной!",
        }

    if kind == "postpone_task":
        from app import provenance
        from app.db import changed, revision
        from app.session_context import update_working_memory

        task_id = str(prop.get("task_id") or "")
        origins = provenance.origins_for(c, user_id, "task", task_id)
        if origins:
            provenance.require(c, user_id, origins)
        row = c.execute(
            "SELECT t.title, t.deadline FROM tasks t WHERE t.id=? AND t.user_id=?",
            (task_id, user_id),
        ).fetchone()
        if not row:
            return None
        if prop.get("new_deadline"):
            new_dl = _parse_deadline_str(str(prop["new_deadline"]), timezone_name)
        else:
            cur_dl = _parse_deadline_str(str(row["deadline"] or ""), timezone_name)
            new_dl = cur_dl + timedelta(days=1)
        c.execute(
            "INSERT INTO user_state (user_id, revision) VALUES (?, 0) ON CONFLICT(user_id) DO NOTHING",
            (user_id,),
        )
        c.execute(
            "UPDATE tasks SET deadline=? WHERE user_id=? AND id=?",
            (new_dl.isoformat(), user_id, task_id),
        )
        revision(c, user_id)
        changed(c, user_id, "task.updated", task_id)
        update_working_memory(
            user_id,
            active_task_id=task_id,
            active_task_title=str(row["title"]),
            active_proposal_id=None,
        )
        return {
            "applied": True,
            "kind": "postpone_task",
            "task_id": task_id,
            "deadline": new_dl.isoformat(),
            "text": f"📅 Задача «{row['title']}» перенесена на {new_dl.strftime('%d.%m %H:%M')}!",
        }

    if kind == "web_watch":
        from app.web_watcher import check_target_for_changes, create_watch_target

        target = create_watch_target(
            c,
            user_id=user_id,
            url=prop["url"],
            title=prop.get("title"),
            selector=prop.get("selector", ""),
            interval_hours=24,
        )
        check_target_for_changes(c, user_id=user_id, target_id=target["id"])
        return {
            "applied": True,
            "kind": "web_watch",
            "target_id": target["id"],
            "text": f"✅ Мониторинг страницы {prop['url']} подтверждён и активирован!",
        }

    if kind == "external_export":
        from app.google_connector import create_google_doc
        from app.notion_github_connector import export_notes_to_notion
        from app.provenance import allowed as origins_allowed
        from app.provenance import document_agent_origins

        doc_id = str(prop.get("doc_id") or "")
        if not doc_id or not origins_allowed(
            c, user_id, document_agent_origins(c, user_id, doc_id)
        ):
            return None

        target = str(prop.get("target") or "google").lower()
        title = str(prop.get("title") or "Конспект Knowly")
        content = str(prop.get("content") or "")
        if target == "notion":
            res = export_notes_to_notion(c, user_id, title, content)
            return {
                "applied": True,
                "kind": "external_export",
                "target": "notion",
                "url": res.get("url", ""),
                "text": f"✅ Материал «{title}» экспортирован в Notion!\n🔗 {res.get('url', '')}",
            }
        res = create_google_doc(c, user_id, title, content)
        return {
            "applied": True,
            "kind": "external_export",
            "target": "google",
            "url": res.get("url", ""),
            "text": f"✅ Материал «{title}» экспортирован в Google Docs!\n🔗 {res.get('url', '')}",
        }

    return None


def reject_staged_proposal(c, user_id: str, proposal_id: str) -> dict[str, Any] | None:
    """Atomically rejects a pending staged proposal and records pilot funnel telemetry."""
    import json

    from app.agentic_engine import _STAGED_PROPOSALS

    row = c.execute(
        "SELECT user_id, payload_json, status FROM brain_proposals WHERE id=?",
        (proposal_id,),
    ).fetchone()
    if row:
        if row["user_id"] != user_id or row["status"] != "pending":
            return None
        cur = c.execute(
            "UPDATE brain_proposals SET status='rejected' WHERE id=? AND user_id=? AND status='pending'",
            (proposal_id, user_id),
        )
        if getattr(cur, "rowcount", 1) == 0:
            return None
        _STAGED_PROPOSALS.pop(proposal_id, None)
        prop = json.loads(row["payload_json"])
    else:
        mem = _STAGED_PROPOSALS.get(proposal_id)
        if not mem or mem.get("user_id") != user_id or mem.get("status", "pending") != "pending":
            return None
        _STAGED_PROPOSALS.pop(proposal_id, None)
        prop = dict(mem)

    if prop.get("source_chat_id"):
        from app.pilot_telemetry import record_funnel_event

        record_funnel_event(c, user_id, "proposals_rejected")
    from app.session_context import update_working_memory

    update_working_memory(user_id, active_proposal_id=None)
    return {
        "rejected": True,
        "proposal_id": proposal_id,
        "title": str(prop.get("title") or ""),
        "text": f"❌ Предложение «{prop.get('title') or 'Задача'}» отклонено.",
    }


def handle_proposal_callback(c, user_id: str, action: str) -> tuple[str, dict[str, Any]] | None:
    """Handles Telegram inline callbacks for staged proposals (task:create:..., prop:apply:...)."""
    from app.telegram_ui import button, inline, user_zone

    parts = action.split(":")
    if len(parts) != 3 or parts[0] not in ("task", "prop"):
        return None
    cmd, proposal_id = parts[1], parts[2]
    if cmd in ("create", "apply"):
        zone = user_zone(user_id, c)
        applied = apply_staged_proposal(c, user_id, proposal_id, timezone_name=zone.key)
        if not applied:
            return (
                "⚠️ Черновик предложения уже применён или истёк.",
                inline([button("📋 Мои задачи", "tasks")]),
            )
        if applied["kind"] == "create_task":
            task_id = applied["task_id"]
            markup = inline(
                [button("✅ Завершить", f"tc:{task_id}")],
                [button("📋 Все задачи", "tasks")],
            )
            return applied["text"], markup
        return applied["text"], inline([button("📋 Все задачи", "tasks")])

    if cmd == "edit":
        return (
            "✏️ Напишите обновлённые параметры (например, новое время или тему), и я пересоберу предложение!",
            inline([button("📋 Мои задачи", "tasks")]),
        )
    return None


def _pack_telegram_envelope(res: OrchestratorResult, raw_text: str) -> dict[str, Any]:
    env: dict[str, Any] = {
        "text": res.text,
        "reply_markup": res.reply_markup,
        "action": res.action_type,
    }
    if res.photo_bytes:
        env["photo_export"] = {
            "user_query": raw_text,
            "precomputed_photo_b64": base64.b64encode(res.photo_bytes).decode("ascii"),
            "caption": res.text[:200],
            "is_modification": res.action_type == "modify_visual",
            "skip_context_overwrite": True,
        }
    if res.file_bytes:
        env["raw_file_export"] = {
            "filename": res.filename or "Attachment.xlsx",
            "file_bytes_b64": base64.b64encode(res.file_bytes).decode("ascii"),
            "caption": f"📎 {res.filename or 'Файл'}",
        }
    return env


async def orchestrate_telegram_turn(
    user_id: str,
    text: str,
    c=None,
    timezone_name: str = "Asia/Qyzylorda",
    message_id: str | None = None,
    structured_data: dict[str, Any] | None = None,
    allow_cloud: bool = True,
) -> dict[str, Any] | None:
    """Unified Telegram worker adapter:
    - Preserves personal document RAG pass-through to agent.chat().
    - Checks active Socratic state BEFORE running NLU.
    - Runs classify_intent_fast ONCE and passes `preclassified` downstream (zero duplicate calls).
    - Preserves both photo_bytes and file_bytes (.xlsx) attachments.
    """
    clean = (text or "").strip()
    if not clean:
        return None

    # 1. Personal document search & consent-guarded Brave commands delegate to worker paths
    if re.search(
        r"\b(?:в|по)\s+мо(?:их|им)\s+(?:материал[а-я]*|документ[а-я]*|файл[а-я]*|запис[а-я]*)",
        clean,
        re.IGNORECASE,
    ):
        return None

    from app.web_search import intent as web_search_intent

    if web_search_intent(clean) is not None:
        return None

    # 1.5 Explicit memory commands or pending clarification flow
    from app.session_context import get_pending_clarification

    if _handle_memory_or_context_command(user_id, clean) is not None or get_pending_clarification(
        user_id
    ):
        res = await process_user_request(clean, user_id=user_id, channel="telegram")
        return _pack_telegram_envelope(res, clean)

    # 2. Active Socratic fast-path BEFORE NLU call (with Smart Escape)
    soc_state = get_socratic_state(user_id)
    if soc_state and soc_state.is_active:
        if _is_explicit_escape_from_socratic(clean):
            reset_socratic_state(user_id)
        else:
            res = await process_user_request(clean, user_id=user_id, channel="telegram")
            return _pack_telegram_envelope(res, clean)

    active_vis_dict = _active_visual_to_dict(user_id)
    recent_summary = get_session_summary_for_llm(user_id)
    structured = await classify_intent_fast(
        clean,
        recent_context=recent_summary,
        active_visual=active_vis_dict,
        allow_cloud=allow_cloud,
    )

    # 3. Level 2 Multi-Step ReAct Path
    if structured.requires_agentic_loop or structured.intent == IntentType.COMPLEX_AGENTIC:
        res = await process_user_request(
            clean, user_id=user_id, channel="telegram", preclassified=structured
        )
        return _pack_telegram_envelope(res, clean)

    # 4. Existing database-backed Telegram actions (study notes, exports, auth hub, task completion)
    if c is not None:
        from app.chat_actions import execute_chat_action

        legacy_action = execute_chat_action(
            c,
            user_id,
            clean,
            timezone_name=timezone_name,
            message_id=message_id,
            structured_data=structured_data,
        )
        if legacy_action:
            return legacy_action

    # 5. Semantic NLU catch-all for informal phrasing missed by static regexes
    if structured.intent != IntentType.CHAT:
        res = await process_user_request(
            clean, user_id=user_id, channel="telegram", preclassified=structured
        )
        return _pack_telegram_envelope(res, clean)

    return None
