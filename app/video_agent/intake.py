"""app/video_agent/intake.py - Stateful 'Analyze First, Render After Approval' intake gate."""

from __future__ import annotations

import html
import json
import logging
import os
import re
import time
from typing import Any

from dotenv import load_dotenv
from pydantic import BaseModel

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
_LAST_RENDER_CACHE: dict[str, dict[str, Any]] = {}

VIDEO_INTAKE_PROMPT = """Ты ведущий продюсер Product Launch и Editorial видео (уровень Apple, Anthropic, Linear).
Проанализируй ВСЮ историю сообщений пользователя и список вложений.
Извлеки ТОЛЬКО реально указанные данные:
- subject_type: "product" (SaaS/сервис/приложение/инструмент) или "concept_or_trend" (явление, тренд, технология, тема вроде "Vibe-coding по всему миру", "будущее ИИ")
- product_name: точное название продукта или ключевой темы целиком с дефисами (например "Vibe-coding", "AI-ассистент", "Knowly"). НИКОГДА не ставь сюда название стиля ("Anthropic", "Apple", "Google", "Linear", "Raycast", "Notion"), если оно идёт после слов "в стиле / стиль / style / like"!
- topic_title: краткое название темы или продукта для заголовка
- one_line_pitch: суть продукта или темы в 1 короткой фразе
- key_features: 2–3 ключевых тезиса/функции из слов пользователя (или пустой список, если не названы)
- verified_metrics: ТОЛЬКО реальные цифры от пользователя (НИКОГДА не выдумывай метрики!)
- cta_text: призыв к действию (если упомянут)
- aspect_ratio: "16:9", "9:16" или "1:1"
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

_IMPATIENCE_OR_CONTINUE_PHRASES = (
    "давай уже",
    "я тебе говорю",
    "говорю же",
    "хватит вопросов",
    "без лишних вопросов",
    "не спрашивай",
    "хватит спрашивать",
    "делай уже",
    "начинай уже",
    "продолжай",
    "ну давай",
    "запускай уже",
)

_CANCEL_WORDS = (
    "/cancel",
    "отмена",
    "отмени",
    "отбой",
    "не надо",
    "стоп",
    "заново",
    "сброс",
    "сбрось",
    "cancel",
)

_STYLE_BRAND_NAMES = {
    "anthropic",
    "антропик",
    "apple",
    "эппл",
    "google",
    "гугл",
    "linear",
    "линеар",
    "raycast",
    "notion",
    "stripe",
    "framer",
    "cursor",
    "obsidian",
    "обсидиан",
}

_GENERIC_PRODUCT_WORDS = {
    "крутой",
    "крутое",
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
    "стиль",
    "тема",
    "тему",
    "формат",
    "звук",
    "музыка",
    "sfx",
}

_CONCEPT_TREND_SIGNALS = (
    "vibe-coding",
    "vibecoding",
    "вайбкодинг",
    "вайб-кодинг",
    "по всему миру",
    "тренд",
    "феномен",
    "будущее",
    "история",
    "индустри",
    "эпох",
    "культур",
    "революци",
    "явление",
    "мир ",
    "разработк",
)

_STYLE_CLAUSE_RX = re.compile(
    r"\b(?:в\s+стиле|стиль|style|like|под)\s+[A-Za-zА-Яа-яЁё0-9 _-]{1,40}(?=$|[,.;!?])",
    re.IGNORECASE,
)


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=False)


def _normalize_title_candidate(val: str) -> str:
    clean = re.sub(r"\s+", " ", str(val or "")).strip(" .,:;\"'«»—-")
    clean = re.sub(r"(?:\s+\d+[.)]?)+$", "", clean).strip(" .,:;\"'«»—-")
    if not clean or re.fullmatch(r"[\d\W_]+", clean):
        return ""
    return clean[:64]


def _is_valid_subject_title(cand: str) -> bool:
    norm = _normalize_title_candidate(cand)
    if not norm or len(norm) < 2:
        return False
    low = norm.lower()
    if low in _STYLE_BRAND_NAMES or low in _GENERIC_PRODUCT_WORDS:
        return False
    if any(p in low for p in _IMPATIENCE_OR_CONTINUE_PHRASES):
        return False
    tokens = [t.strip(".,!?:;\"'«»") for t in low.split() if t.strip(".,!?:;\"'«»")]
    if not tokens:
        return False
    if all(t in _STYLE_BRAND_NAMES or t in _GENERIC_PRODUCT_WORDS or t.isdigit() for t in tokens):
        return False
    if tokens[0] in _STYLE_BRAND_NAMES and len(tokens) == 1:
        return False
    return True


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


def _ensure_last_render_table(conn: Any) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS video_last_renders(
          user_id TEXT PRIMARY KEY,
          payload_json TEXT NOT NULL,
          updated_at DOUBLE PRECISION NOT NULL
        )
        """
    )


def save_last_rendered_video(
    user_id: str,
    *,
    manifest_path: str,
    product_name: str,
    aspect_ratio: str,
    scenes: list[dict[str, Any]],
) -> None:
    payload = {
        "user_id": user_id,
        "manifest_path": str(manifest_path),
        "product_name": str(product_name or "Product"),
        "aspect_ratio": str(aspect_ratio or "16:9"),
        "scenes": list(scenes or []),
        "updated_at": time.time(),
    }
    _LAST_RENDER_CACHE[user_id] = payload
    try:
        from app.db import db

        with db(write=True) as c:
            _ensure_last_render_table(c)
            c.execute(
                "INSERT INTO video_last_renders (user_id, payload_json, updated_at) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET payload_json=excluded.payload_json, "
                "updated_at=excluded.updated_at",
                (user_id, json.dumps(payload, ensure_ascii=False), payload["updated_at"]),
            )
    except Exception as exc:
        _log.debug("Last render DB save fallback (%s): %s", user_id, exc)


def get_last_rendered_video(user_id: str) -> dict[str, Any] | None:
    if user_id in _LAST_RENDER_CACHE:
        return _LAST_RENDER_CACHE[user_id]
    try:
        from app.db import db

        with db(write=False) as c:
            _ensure_last_render_table(c)
            row = c.execute(
                "SELECT payload_json FROM video_last_renders WHERE user_id=?",
                (user_id,),
            ).fetchone()
            if row and row[0]:
                data = json.loads(row[0])
                if isinstance(data, dict):
                    _LAST_RENDER_CACHE[user_id] = data
                    return data
    except Exception:
        pass
    return None


def clear_last_rendered_video(user_id: str) -> None:
    _LAST_RENDER_CACHE.pop(user_id, None)
    try:
        from app.db import db

        with db(write=True) as c:
            _ensure_last_render_table(c)
            c.execute("DELETE FROM video_last_renders WHERE user_id=?", (user_id,))
    except Exception:
        pass


class ScenePatchRequest(BaseModel):
    scene_index: int
    new_headline: str | None = None
    new_subline: str | None = None
    new_broll_query: str | None = None


_SCENE_NUM_PATTERNS = (
    re.compile(r"(?:сцен[аеуы]?|кадр[аеу]?|слайд[аеу]?|scene|shot)\s*#?\s*(\d{1,2})", re.I),
    re.compile(
        r"(\d{1,2})\s*-?\s*(?:й|я|ю|е|ой|ая|ую|ое|th|rd|nd|st)?\s*(?:сцен[аеуы]?|кадр[аеу]?|слайд[аеу]?|scene|shot)",
        re.I,
    ),
)
_EDIT_CUE_RE = re.compile(
    r"(?:поменя|замен|измен|исправ|перепиш|обнов|постав|сделай|убер|change|replace|edit|update|rewrite|swap|set)",
    re.I,
)
_EXPLICIT_COLON_SCENE_RE = re.compile(
    r"^\s*(?:сцена|кадр|слайд|scene|shot)?\s*#?\s*(\d{1,2})\s*:\s*(.+)$",
    re.I,
)


def parse_video_scene_patch_request(text: str, *, max_scenes: int = 12) -> ScenePatchRequest | None:
    """Parses single-scene post-edit requests like 'замени текст в 4-й сцене на ...'."""
    clean = " ".join(str(text or "").strip().split())
    if not clean:
        return None

    scene_idx: int | None = None
    explicit_colon = _EXPLICIT_COLON_SCENE_RE.match(clean)
    for pat in _SCENE_NUM_PATTERNS:
        m = pat.search(clean)
        if m:
            scene_idx = int(m.group(1))
            break
    if scene_idx is None and explicit_colon:
        scene_idx = int(explicit_colon.group(1))

    if scene_idx is None or scene_idx < 1 or scene_idx > max_scenes:
        return None

    has_cue = bool(_EDIT_CUE_RE.search(clean)) or bool(explicit_colon)
    if not has_cue:
        return None

    value = ""
    instruction_head = clean
    quote_matches = list(re.finditer(r"[«\"']([^«»\"']{2,140})[»\"']", clean))
    if quote_matches:
        last_q = quote_matches[-1]
        value = last_q.group(1).strip()
        instruction_head = clean[: last_q.start()].strip()
    else:
        split_m = re.search(
            r"(?:\bна\b|\bto\b|\bв\b\s+вид[еа]|:)\s+(.+)$",
            clean,
            flags=re.I,
        )
        if explicit_colon and not _EDIT_CUE_RE.search(clean.split(":", 1)[0]):
            value = explicit_colon.group(2).strip()
            instruction_head = clean.split(":", 1)[0]
        elif split_m:
            # Find the last 'на <val>' / 'to <val>' / ': <val>' that appears AFTER edit cue/scene mention
            parts = list(re.finditer(r"(?:\bна\b|\bto\b|:)\s+", clean, flags=re.I))
            if parts:
                last_sep = parts[-1]
                value = clean[last_sep.end() :].strip()
                instruction_head = clean[: last_sep.start()].strip()

    value = re.sub(r"^[«\"'`]+|[»\"'`]+$", "", value).strip()
    if len(value) < 2:
        return None

    head_low = instruction_head.lower()
    if re.search(
        r"b-?roll|фон\w*|видео\w*|футаж\w*|ролик\w*|картинк\w*|background|footage|clip", head_low
    ):
        return ScenePatchRequest(scene_index=scene_idx, new_broll_query=value)
    if re.search(r"подзаголов\w*|subline|описан\w*|нижн\w*|мелк\w*|subtitle", head_low):
        return ScenePatchRequest(scene_index=scene_idx, new_subline=value)
    return ScenePatchRequest(scene_index=scene_idx, new_headline=value)


def format_rendered_scenes_menu(last_render: dict[str, Any]) -> str:
    product = html.escape(str(last_render.get("product_name") or "Product"))
    aspect = html.escape(str(last_render.get("aspect_ratio") or "16:9"))
    scenes = list(last_render.get("scenes") or [])
    lines = [f"✏️ <b>Редактор сцен — «{product}»</b> (<code>{aspect}</code>)\n"]
    for idx, sc in enumerate(scenes, start=1):
        hl = html.escape(str(sc.get("headline") or sc.get("title") or f"Сцена {idx}"))
        sub = str(sc.get("subline") or "").strip()
        prim = html.escape(str(sc.get("primitive") or ""))
        sub_part = f" — <i>{html.escape(sub)}</i>" if sub else ""
        prim_part = f" <code>[{prim}]</code>" if prim else ""
        lines.append(f"<b>{idx}.</b> {hl}{sub_part}{prim_part}")
    lines.append(
        "\nНапиши, что поменять (пересоберу только эту сцену без потери музыки и темпа):\n"
        '• <code>замени текст в 2-й сцене на "Точный звук за 1 клик"</code>\n'
        "• <code>поменяй фон в 3-й сцене на studio microphone close up</code>"
    )
    return "\n".join(lines)


def _detect_preset(
    low: str, existing: VisualPresetId = "apple_obsidian"
) -> tuple[VisualPresetId, bool]:
    if any(k in low for k in ("anthropic", "антропик", "swiss editorial", "терракот")):
        return "anthropic_editorial", True
    if any(k in low for k in ("google clean", "google_clean", "clean studio", "stripe")):
        return "google_clean", True
    if any(k in low for k in ("linear", "линеар", "monochrome", "монохром", "precision_mono")):
        return "linear_monochrome", True
    if any(k in low for k in ("apple", "эппл", "obsidian", "обсидиан")):
        return "apple_obsidian", True
    if "стиль" in low or "style" in low:
        return existing, True
    return existing, False


def _detect_aspect(low: str, existing: AspectRatio = "16:9") -> AspectRatio:
    return parse_locked_video_spec(low, fallback_aspect=existing).aspect_ratio


def _detect_audio_mode(
    low: str, existing: AudioMode = "music_and_sfx_only"
) -> tuple[AudioMode, bool]:
    if any(
        k in low
        for k in (
            "без диктора",
            "без озвуч",
            "только музык",
            "чистую музык",
            "чистая музык",
            "музыка и sfx",
            "музыку +",
            "sfx в бит",
            "music_and_sfx_only",
        )
    ):
        return "music_and_sfx_only", True
    if any(
        k in low for k in ("с диктор", "с озвуч", "озвучк", "голос", "with_voiceover", "voiceover")
    ):
        return "with_voiceover", True
    return existing, False


def _extract_duration(low: str, existing: int = 30) -> int:
    m = re.search(r"\b(\d{2})\s*(?:сек|секунд|s|sec)\b", low)
    if m:
        val = int(m.group(1))
        return max(25, min(40, val))
    return existing


def _strip_style_clauses_and_numbering(text: str) -> list[str]:
    """Splits multiline numbered replies into clean clauses with style mentions stripped out."""
    clean_lines: list[str] = []
    for raw_line in str(text or "").splitlines():
        line = re.sub(r"^\s*\d+[.)]?\s*", "", raw_line).strip()
        if not line:
            continue
        # Remove style clauses like "в стиле Anthropic", "стиль Linear", "style Apple"
        stripped = _STYLE_CLAUSE_RX.sub("", line).strip(" ,.;:-")
        if stripped:
            clean_lines.append(stripped)
    return clean_lines


def _extract_product_name_and_topic(text: str) -> tuple[str, str]:
    """Safely extracts product_name or topic_title without truncated hyphenation or style leakage."""
    from app.video_agent.copywriter import strip_raw_speech_fillers

    lines = _strip_style_clauses_and_numbering(text)
    explicit_product_patterns = [
        r"(?:для|про|о|запуск)\s+(?:AI[- ]сервиса|AI[- ]инструмента|ИИ[- ]инструмента|сервиса|инструмента|продукта|приложения|платформы)\s+([A-Za-zА-Яа-яЁё0-9][A-Za-zА-Яа-яЁё0-9._-]*(?:\s+[A-Za-zА-Яа-яЁё0-9._-]+){0,3}?)(?=\s*(?:[:.,!?—]|\s+-\s+|\s+(?:который|которая|он|она|парсит|делает|помогает|в\s+стиле|стиль|$)))",
        r"(?:продукт|сервис|инструмент|платформа|бренд)\s*[:—]\s*([A-Za-zА-Яа-яЁё0-9][A-Za-zА-Яа-яЁё0-9._-]*(?:\s+[A-Za-zА-Яа-яЁё0-9._-]+){0,3}?)(?=\s*(?:[:.,!?—]|\s+-\s+|$))",
        r"«([^»]{2,48})»",
    ]
    for line in lines:
        for pat in explicit_product_patterns:
            m = re.search(pat, line, re.IGNORECASE)
            if m:
                cand = _normalize_title_candidate(m.group(1))
                if _is_valid_subject_title(cand):
                    return cand, cand

    # Topic / concept pattern ("про Vibe-coding", "о будущем ИИ", "на тему фотосинтез")
    topic_patterns = [
        r"(?:про|о|об|на\s+тему|по\s+теме)\s+([A-Za-zА-Яа-яЁё0-9][A-Za-zА-Яа-яЁё0-9 ._-]{1,56}?)(?=\s*(?:[,.;!?—]|\s+-\s+|\s+(?:\d+:\d+|\d+\s*сек|в\s+стиле|стиль|без\s+диктора|только\s+музык)|$))",
    ]
    for line in lines:
        cleaned_line = strip_raw_speech_fillers(line)
        cleaned_line = re.sub(
            r"^(?:вообщем|в\s+общем|короче|типа|ну)\s+",
            "",
            cleaned_line,
            flags=re.IGNORECASE,
        ).strip()
        for pat in topic_patterns:
            m = re.search(pat, cleaned_line, re.IGNORECASE)
            if m:
                cand = _normalize_title_candidate(m.group(1))
                if _is_valid_subject_title(cand):
                    # Split overly long phrase like "vibecoding по всему миру" if needed cleanly
                    return cand, cand

    return "", ""


def _should_upgrade_title(existing: str, candidate: str) -> bool:
    if not _is_valid_subject_title(candidate):
        return False
    ex_norm = _normalize_title_candidate(existing)
    if not ex_norm:
        return True
    cand_norm = _normalize_title_candidate(candidate)
    ex_low = ex_norm.lower()
    cand_low = cand_norm.lower()
    if ex_low == cand_low:
        # Prefer hyphenated / cased form if identical ignoring hyphens
        return "-" in cand_norm and "-" not in ex_norm
    # Only upgrade if existing looks like a truncated prefix of candidate (e.g. "Vibe" -> "Vibe-coding")
    if cand_low.startswith(ex_low) and len(cand_norm) > len(ex_norm):
        return True
    return False


def _detect_subject_type(message: str, brief: CreativeBrief) -> tuple[str, bool]:
    low = f"{message} {brief.product_name} {brief.topic_title} {brief.one_line_pitch}".lower()
    has_saas_noun = bool(
        re.search(
            r"\b(?:сервис\w*|инструмент\w*|приложени\w*|платформ\w*|продукт\w*|saas|api|cli|sdk)\b",
            low,
        )
    )
    if has_saas_noun and not any(sig in low for sig in ("vibe-coding", "vibecoding", "вайбкодинг")):
        return "product", False
    if any(sig in low for sig in _CONCEPT_TREND_SIGNALS):
        return "concept_or_trend", True
    if not has_saas_noun and re.search(r"\b(?:про|о|об|на\s+тему)\s+\S+", message.lower()):
        return "concept_or_trend", True
    return brief.subject_type, brief.subject_type == "concept_or_trend"


def _extract_features_and_pitch(text: str, product_name: str) -> tuple[str, list[str]]:
    from app.video_agent.copywriter import strip_raw_speech_fillers

    lines = _strip_style_clauses_and_numbering(text)
    pitch = ""
    features: list[str] = []

    for line in lines:
        low_l = line.lower()
        # Skip audio / style / confirmation-only lines from turning into product pitch
        if any(
            tok in low_l
            for tok in (
                "оставляем чистую музыку",
                "музыка +",
                "sfx в бит",
                "формат 16:9",
                "формат 9:16",
            )
        ):
            continue
        if any(p in low_l for p in _IMPATIENCE_OR_CONTINUE_PHRASES):
            continue

        sep_match = re.search(r"(?:[:—]| - )", line)
        if sep_match:
            after_sep = line[sep_match.end() :]
            clause = re.split(
                r"\.\s*(?=\d{2}:\d|\d+\s*сек|т[её]мн|светл|стиль|только\s+музык|с\s+озвуч)",
                after_sep,
                maxsplit=1,
                flags=re.IGNORECASE,
            )[0].strip(" .")
            clause = strip_raw_speech_fillers(clause)
            if clause and len(clause.split()) >= 2:
                pitch = pitch or clause[:140]
                parts = re.split(r"\s*(?:,|;|\bи\b|\bа\s+также\b)\s*", clause)
                for p in parts:
                    p_clean = strip_raw_speech_fillers(p)
                    if len(p_clean.split()) >= 2 and not re.match(
                        r"^(?:\d+:\d+|\d+\s*сек|стиль|только\s+музык)", p_clean, re.IGNORECASE
                    ):
                        features.append(p_clean[:64])

        m_desc = re.search(
            r"(?:который|которая|чтобы|помогает|созда[её]т|делает|парсит|понимает|собирает|автоматизирует|умеет)\s+([^.!?\n]{8,120})",
            line,
            re.IGNORECASE,
        )
        if m_desc and not pitch:
            pitch = strip_raw_speech_fillers(m_desc.group(0))
            for part in re.split(r"\s*(?:,|;|\bи\b)\s*", m_desc.group(1)):
                pt = strip_raw_speech_fillers(part)
                if len(pt.split()) >= 2:
                    features.append(pt[:64])

        # Numbered clarification line answering "what is it about" (e.g. "Вообщем про vibecoding по всему миру")
        m_about = re.search(r"(?:про|о|об)\s+([^.!?\n]{4,110})", line, re.IGNORECASE)
        if m_about and not pitch and len(line.split()) >= 3:
            cleaned_about = strip_raw_speech_fillers(m_about.group(1))
            if cleaned_about and cleaned_about.lower() != product_name.lower():
                pitch = cleaned_about[:140]

        if not features and product_name and len(line.split()) >= 5:
            for chunk in re.split(r"[,;]+", line):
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


def _synthesize_concept_theses(brief: CreativeBrief) -> CreativeBrief:
    """Auto-builds 3-4 concrete editorial theses when brief is a trend/concept or after clarification."""
    out = brief.model_copy(deep=True)
    topic = (out.topic_title or out.product_name or "Новый подход").strip()
    if not out.product_name:
        out.product_name = topic
    if not out.topic_title:
        out.topic_title = out.product_name

    pitch_low = (out.one_line_pitch or "").lower()
    topic_low = topic.lower()
    if "vibe" in topic_low or "вайб" in topic_low or "vibe" in pitch_low:
        if not out.one_line_pitch or len(out.one_line_pitch.split()) < 3:
            out.one_line_pitch = "Код на естественном языке без барьеров входа по всему миру"
        if len(out.key_features) < 2:
            out.key_features = [
                "От идеи до рабочего прототипа за минуты",
                "Фокус на замысле, а не на синтаксисе",
                "Новая волна разработчиков и создателей",
            ]
        return out

    if out.subject_type == "concept_or_trend":
        if not out.one_line_pitch:
            out.one_line_pitch = f"{topic}: главная идея, контекст и практический результат"
        if len(out.key_features) < 2:
            out.key_features = [
                f"Почему {topic} меняет правила игры",
                "Ключевые принципы и живые сценарии",
                "Что это даёт на практике уже сейчас",
            ]
        return out

    if not out.one_line_pitch:
        out.one_line_pitch = f"{topic}: быстрый результат без лишней рутины"
    if len(out.key_features) < 2:
        out.key_features = [
            "Быстрый старт без сложной настройки",
            "Понятный интерфейс и точный результат",
            "Готовый итог за один проход",
        ]
    return out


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
    new_preset, preset_set = _detect_preset(low, brief.visual_preset)
    brief.visual_preset = new_preset
    if preset_set:
        brief.explicit_style_set = True
    exp_world = detect_explicit_visual_world(low)
    if exp_world:
        brief.explicit_visual_world = exp_world
        brief.explicit_style_set = True

    new_audio, audio_set = _detect_audio_mode(low, brief.audio_mode)
    brief.audio_mode = new_audio
    if audio_set:
        brief.explicit_audio_set = True

    if any(
        phrase in low
        for phrase in ("сразу рендери без вопросов", "без вопросов", "render without asking")
    ):
        brief.skip_confirmation = True

    prod, topic = _extract_product_name_and_topic(message)
    if prod and _should_upgrade_title(brief.product_name, prod):
        brief.product_name = prod
    if topic and _should_upgrade_title(brief.topic_title, topic):
        brief.topic_title = topic

    subj_type, _ = _detect_subject_type(message, brief)
    brief.subject_type = subj_type  # type: ignore[assignment]

    pitch, feats = _extract_features_and_pitch(message, brief.product_name or brief.topic_title)
    if pitch and (not brief.one_line_pitch or len(pitch) > len(brief.one_line_pitch)):
        brief.one_line_pitch = pitch
    if feats:
        merged = list(brief.key_features)
        for ft in feats:
            if ft and ft not in merged:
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
    if not (brief.product_name.strip() or brief.topic_title.strip()):
        missing.append("product_name")
    if not brief.one_line_pitch.strip() and not brief.key_features:
        missing.append("key_features")
    return missing


def _build_clarification_reply(brief: CreativeBrief, missing: list[str]) -> tuple[str, list[str]]:
    preset_lbl = PRESET_META[brief.visual_preset]["label"]
    subj_name = (brief.product_name or brief.topic_title).strip()
    is_concept = brief.subject_type == "concept_or_trend"

    understood_parts: list[str] = []
    if subj_name:
        label_kind = "тема" if is_concept else "продукт"
        understood_parts.append(f"{label_kind} <b>{_esc(subj_name)}</b>")
    if brief.one_line_pitch:
        understood_parts.append(f"суть: <i>{_esc(brief.one_line_pitch)}</i>")
    understood_parts.append(
        f"формат <code>{_esc(brief.aspect_ratio)}</code>, ~<code>{brief.duration_sec}с</code>"
    )
    understood_parts.append(f"стиль <b>{_esc(preset_lbl)}</b>")

    questions: list[str] = []
    q_idx = 1
    if "product_name" in missing:
        questions.append(
            f"{q_idx}. <b>О каком продукте или теме ролик и что главное показать?</b> "
            "(Например: <i>«Сервис Knowly: собирает конспекты и строит графики»</i> или тема тренда)."
        )
        q_idx += 1
    elif "key_features" in missing:
        if is_concept:
            questions.append(
                f"{q_idx}. <b>На каких акцентах построить историю про «{_esc(subj_name)}»?</b> "
                "(Например: масштаб тренда, реальный пример или главный вывод)."
            )
        else:
            questions.append(
                f"{q_idx}. <b>Какие 2–3 главные возможности «{_esc(subj_name)}» показать?</b>"
            )
        q_idx += 1

    if not brief.explicit_style_set:
        questions.append(
            f"{q_idx}. <b>Формат и стиль оставляем такими?</b> "
            f"(<code>{_esc(brief.aspect_ratio)}</code>, {brief.duration_sec}с, <b>{_esc(preset_lbl)}</b> — "
            "или выбери Anthropic Editorial / Google Clean / Linear)."
        )
        q_idx += 1

    if not brief.explicit_audio_set:
        questions.append(
            f"{q_idx}. <b>Звук:</b> оставляем чистую музыку + студийные SFX в бит (рекомендую), "
            "или добавить дикторскую озвучку / ваши скриншоты?"
        )

    if not questions:
        questions.append(
            "1. <b>Уточни пару деталей по акцентам</b> или просто напиши <i>«давай дальше»</i> — "
            "я сам предложу сильные тезисы в плане."
        )

    msg = (
        "🎬 <b>Уточню пару деталей перед сборкой плана</b>\n\n"
        f"<b>Что я уже понял:</b> {', '.join(understood_parts)}.\n\n"
        "<b>Ответь коротко:</b>\n" + "\n".join(questions[:3])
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
    subj = brief.product_name or brief.topic_title or "Запуск"
    return tighten_headline(f"Новый ритм с {subj}", max_words=5)


def build_creative_plan(brief: CreativeBrief) -> CreativePlan:
    """Builds a dynamic multi-contrast Creative Plan in pure Telegram HTML."""
    preset = PRESET_META[brief.visual_preset]
    prod = (brief.product_name or brief.topic_title or "Продукт").strip()
    feat1 = (
        brief.key_features[0]
        if len(brief.key_features) >= 1
        else (brief.one_line_pitch or "Главная идея в одном кадре")
    )
    feat2 = brief.key_features[1] if len(brief.key_features) >= 2 else "Точный результат без рутины"

    hook_h = _default_hook_headline(brief)
    dur = float(brief.duration_sec)
    s_durs = [
        round(dur * 0.11, 1),
        round(dur * 0.12, 1),
        round(dur * 0.10, 1),
        round(dur * 0.25, 1),
        round(dur * 0.14, 1),
        round(dur * 0.13, 1),
        round(dur * 0.15, 1),
    ]
    if s_durs[-1] < 3.0:
        s_durs[-1] = 3.0

    raw_scenes = [
        (
            "AppleKineticTypeScene",
            hook_h,
            "Кинетический хук поверх объёмного WebGL 3D-фона",
            "dark",
            None,
            ["sub_impact"],
        ),
        (
            "ContrastSplitScene",
            tighten_headline("От рутины к результату", 4),
            "Контрастная шторка: старый подход → новый ритм",
            "light",
            None,
            ["whoosh_soft"],
        ),
        (
            "FullBleedMotionBrollScene",
            tighten_headline(feat2, 4),
            "Живой motion B-Roll или 3D WebGL сцена с титром",
            "media",
            "minimalist tech workflow studio lighting",
            ["whoosh_soft"],
        ),
        (
            "Continuous3DUiWorld",
            tighten_headline("Показ в действии", 4),
            f"Непрерывный 3D-полёт камеры: «{feat1}»",
            "dark",
            None,
            ["ui_click", "sub_impact"],
        ),
        (
            "RapidKineticBeatsScene",
            tighten_headline(feat1, 4),
            f"Ритмичные тезисы в бит: {feat1} · {feat2}",
            "accent",
            None,
            ["sub_impact", "ui_click"],
        ),
        (
            "ContrastSplitScene",
            tighten_headline("Главный эффект", 4),
            "Чистый вывод с высоким контрастом",
            "light",
            None,
            ["ui_click"],
        ),
        (
            "BrandLockupScene",
            tighten_headline(prod, 4),
            f"Финальный акцент + CTA «{brief.cta_text or 'Попробовать сейчас'}»",
            "dark",
            None,
            ["shimmer_outro"],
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
        "Трек из музыкального сейфа (-13 dB) + чистая музыка и студийные SFX из 99Sounds (-5 dB) в бит"
        if brief.audio_mode == "music_and_sfx_only"
        else "Музыка с авто-приглушением (ducking -28 dB) + диктор edge-tts + студийные SFX"
    )
    broll_note = "WebGL 3D (Three.js) и/или строгий отбор .mp4 футажей (0 статичных фото)"

    scene_lines = [
        (
            f"  {s.index}. <code>[{s.start_sec:.1f}s – {s.start_sec + s.duration_sec:.1f}s]</code> "
            f"<b>{_esc(s.scene_type)}</b> — «{_esc(s.headline)}» ({_esc(s.subtext)})"
        )
        for s in previews
    ]
    res_label = (
        "1080×1920 (9:16)"
        if brief.aspect_ratio == "9:16"
        else ("1080×1080 (1:1)" if brief.aspect_ratio == "1:1" else "1920×1080 (16:9)")
    )
    formatted = (
        f"🎥 <b>Creative Plan — Launch для «{_esc(prod)}»</b>\n\n"
        f"• <b>Стиль:</b> {_esc(preset['label'])}\n"
        f"• <b>Палитра:</b> {_esc(preset['palette'])}\n"
        f"• <b>Шрифты:</b> {_esc(preset['font_pair'])}\n"
        f"• <b>Формат и длительность:</b> <code>{_esc(res_label)}</code>, ~<code>{brief.duration_sec}с</code>, <code>30 fps</code>\n"
        f"• <b>Звук и SFX:</b> {_esc(audio_desc)}\n"
        f"• <b>Визуал:</b> {_esc(broll_note)}\n\n"
        f"<b>Раскадровка ({len(previews)} сцен, монтаж в бит):</b>\n"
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
    *,
    full_messages: list[str] | None = None,
    attachments: list[str] | None = None,
) -> CreativeBrief:
    """Optionally enriches deterministic brief with FreeAIRouter structured extraction using full history."""
    if os.getenv("KNOWLY_OFFLINE") == "1" or (
        not os.getenv("GROQ_API_KEY") and not os.getenv("GEMINI_API_KEY")
    ):
        return brief
    try:
        from app.ai_router import get_ai_router

        router = get_ai_router()
        att_txt = f"\nAttachments: {attachments}" if attachments else ""
        history_block = "\n".join(f"- {m}" for m in (full_messages or [message])[-6:])
        llm_brief = await router.chat_structured(
            CreativeBrief,
            prompt=(
                f"Full conversation messages so far:\n{history_block}\n\n"
                f"Current deterministic brief JSON: {brief.model_dump_json()}\n"
                f"Latest message: {message}{att_txt}"
            ),
            system_prompt=VIDEO_INTAKE_PROMPT,
            role="fast_nlu",
            max_tokens=900,
        )
        merged = brief.model_copy(deep=True)
        cand_prod = _normalize_title_candidate(llm_brief.product_name)
        cand_topic = _normalize_title_candidate(llm_brief.topic_title)
        if _is_valid_subject_title(cand_prod) and _should_upgrade_title(
            merged.product_name, cand_prod
        ):
            merged.product_name = cand_prod
        if _is_valid_subject_title(cand_topic) and _should_upgrade_title(
            merged.topic_title, cand_topic
        ):
            merged.topic_title = cand_topic
        if llm_brief.subject_type in ("product", "concept_or_trend"):
            # Do not flip explicit concept back to product if concept already confirmed
            if merged.subject_type != "concept_or_trend" or not any(
                sig in f"{merged.product_name} {merged.topic_title}".lower()
                for sig in _CONCEPT_TREND_SIGNALS
            ):
                merged.subject_type = llm_brief.subject_type
        if llm_brief.one_line_pitch and (
            not merged.one_line_pitch
            or len(llm_brief.one_line_pitch.strip()) > len(merged.one_line_pitch)
        ):
            merged.one_line_pitch = llm_brief.one_line_pitch.strip()[:140]
        if llm_brief.key_features and len(merged.key_features) < 2:
            cleaned_kf = [f.strip()[:64] for f in llm_brief.key_features[:3] if f.strip()]
            if cleaned_kf:
                merged.key_features = cleaned_kf
        if llm_brief.cta_text and not merged.cta_text:
            merged.cta_text = llm_brief.cta_text.strip()[:48]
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


def _is_impatience_or_continue(low: str) -> bool:
    clean = re.sub(r"[!.,?]+", "", low).strip()
    if any(p in clean for p in _IMPATIENCE_OR_CONTINUE_PHRASES):
        return True
    tokens = clean.split()
    return len(tokens) <= 5 and any(
        w in tokens for w in ("давай", "делай", "запускай", "продолжай", "хватит")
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
    """State-machine gate: asks at most 1 clarification round, never overwrites topic, outputs clean HTML."""
    clean_msg = (message or "").strip()
    low = clean_msg.lower()
    session = get_intake_session(session_id)

    if _is_cancellation(low):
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

    if clean_msg:
        session.messages.append(clean_msg)
        session.history.append({"role": "user", "text": clean_msg})
    elif attachments:
        merged_atts = list(dict.fromkeys([*(session.brief.attachments or []), *attachments]))
        session.brief.attachments = merged_atts
        if session.plan is not None:
            session.plan = build_creative_plan(session.brief)
        _save_session(session)
        return IntakeTurnResult(
            session_id=session_id,
            state=session.state,
            reply_text="📎 Медиафайл добавлен в видео-проект.",
            brief=session.brief,
            plan=session.plan,
            should_render=False,
        )

    # If awaiting plan approval and user confirms -> RENDERING!
    if session.state == IntakeSessionState.AWAITING_PLAN_APPROVAL and (
        _is_confirmation(low) or _is_impatience_or_continue(low)
    ):
        session.state = IntakeSessionState.RENDERING
        _save_session(session)
        return IntakeTurnResult(
            session_id=session_id,
            state=IntakeSessionState.RENDERING,
            reply_text="🚀 Принято! Собираю сцену в биты, миксую студийный звук и рендерю финальный MP4...",
            brief=session.brief,
            plan=session.plan,
            should_render=True,
        )

    # Extract & merge new user details/edits while preserving already verified subject
    updated_brief = _extract_brief_deterministic(
        clean_msg,
        existing=session.brief,
        attachments=attachments,
    )
    updated_brief = await _llm_enrich_brief(
        clean_msg,
        updated_brief,
        full_messages=list(session.messages),
        attachments=attachments,
    )
    session.brief = updated_brief

    missing = _missing_critical_fields(updated_brief)
    session.missing_fields = missing

    # Hard cap: Ask clarifying questions AT MOST ONCE (clarification_rounds == 0),
    # and break out immediately if the user expresses impatience/continue or provided no new blocker!
    can_ask_once = (
        session.clarification_rounds == 0
        and not updated_brief.skip_confirmation
        and not _is_impatience_or_continue(low)
        and not (session.state == IntakeSessionState.AWAITING_PLAN_APPROVAL)
    )
    if missing and can_ask_once:
        reply_text, questions = _build_clarification_reply(updated_brief, missing)
        session.clarification_rounds += 1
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

    # Second turn (clarification_rounds >= 1) OR impatience OR complete brief:
    # Auto-synthesize any missing pitch/theses and ALWAYS advance to AWAITING_PLAN_APPROVAL!
    if missing or not updated_brief.key_features or not updated_brief.one_line_pitch:
        updated_brief = _synthesize_concept_theses(updated_brief)
        session.brief = updated_brief
        session.missing_fields = []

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
    _LAST_RENDER_CACHE.clear()
