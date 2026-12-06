"""app/artifact_editor.py - Universal Dirty-Node Surgical Editor and Rollback Engine (Phase 4)."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app import artifact_store, ffmpeg_engine, session_context, voice_tts
from app.ai_router import ai_router
from app.study_notes import translit
from app.video_schema import VideoProjectSpec, VideoSceneSpec

_log = logging.getLogger("knowly.artifact_editor")

_ORDINAL_STEMS: tuple[tuple[str, int], ...] = (
    ("перв", 0),
    ("втор", 1),
    ("трет", 2),
    ("четверт", 3),
    ("пят", 4),
    ("шест", 5),
    ("седьм", 6),
    ("восьм", 7),
    ("девят", 8),
    ("десят", 9),
    ("first", 0),
    ("second", 1),
    ("third", 2),
    ("fourth", 3),
    ("fifth", 4),
    ("sixth", 5),
    ("seventh", 6),
    ("eighth", 7),
    ("ninth", 8),
    ("tenth", 9),
)

_MIME_TO_EXT: dict[str, str] = {
    "video/mp4": "mp4",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "text/html": "html",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "image/png": "png",
    "application/zip": "zip",
}

_FORMAT_TO_MIME: dict[str, str] = {
    "mp4": "video/mp4",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pdf": "application/pdf",
    "presentation_pdf": "application/pdf",
    "handbook_pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "html": "text/html",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "mp3": "audio/mpeg",
    "audio": "audio/mpeg",
    "png": "image/png",
    "zip": "application/zip",
}


@dataclass
class ArtifactEditResult:
    artifact_id: str
    artifact_type: str
    version_num: int
    title: str
    summary_text: str
    file_bytes: bytes | None = None
    filename: str = ""
    output_format: str = "text"
    reused_nodes: list[str] = field(default_factory=list)
    dirty_nodes: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


def _nodes_dir() -> Path:
    d = artifact_store.get_artifact_storage_root() / "nodes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _detect_blob_ext(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"%PDF"):
        return ".pdf"
    if data.startswith(b"ID3") or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return ".mp3"
    return ".bin"


def _persist_content_blob(data: bytes) -> tuple[str, str]:
    digest = hashlib.sha256(data).hexdigest()[:16]
    ext = _detect_blob_ext(data)
    target = (_nodes_dir() / f"blob_{digest}{ext}").resolve()
    if not target.is_file():
        target.write_bytes(data)
    return digest, str(target)


def _slide_hash_payload(slide: dict[str, Any]) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for k, v in slide.items():
        if isinstance(v, (bytes, bytearray)):
            normalized[f"{k}_sha256"] = hashlib.sha256(bytes(v)).hexdigest()[:16]
        else:
            normalized[k] = v
    return normalized


def sanitize_spec_for_storage(
    raw_spec: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Strips binary blobs out of spec JSON into content-addressed node files and records manifest entries."""
    manifest: dict[str, Any] = {}

    def _walk(obj: Any, path_prefix: str) -> Any:
        if isinstance(obj, (bytes, bytearray)):
            raw_b = bytes(obj)
            if not raw_b:
                return None
            digest, file_path = _persist_content_blob(raw_b)
            manifest[f"blob:{path_prefix}"] = {"hash": digest, "path": file_path}
            return None
        if isinstance(obj, dict):
            out: dict[str, Any] = {}
            for k, v in obj.items():
                key_path = f"{path_prefix}.{k}" if path_prefix else str(k)
                out[str(k)] = _walk(v, key_path)
            return out
        if isinstance(obj, list):
            return [_walk(item, f"{path_prefix}.{i}") for i, item in enumerate(obj)]
        return obj

    # Record per-slide node hashes before stripping bytes so image updates are tracked too.
    raw_slides = raw_spec.get("slides")
    if isinstance(raw_slides, list):
        for idx, slide in enumerate(raw_slides):
            if isinstance(slide, dict):
                manifest[f"slide:{idx}"] = {
                    "hash": artifact_store.compute_node_hash(_slide_hash_payload(slide))
                }

    clean_spec = _walk(raw_spec, "")
    if not isinstance(clean_spec, dict):
        clean_spec = {}
    return clean_spec, manifest


def _set_nested_path(root: Any, dotted_path: str, value: Any) -> None:
    parts = [p for p in dotted_path.split(".") if p]
    if not parts:
        return
    cur = root
    for token in parts[:-1]:
        if isinstance(cur, list) and token.isdigit():
            idx = int(token)
            if 0 <= idx < len(cur):
                cur = cur[idx]
            else:
                return
        elif isinstance(cur, dict) and token in cur:
            cur = cur[token]
        else:
            return
    leaf = parts[-1]
    if isinstance(cur, list) and leaf.isdigit():
        idx = int(leaf)
        if 0 <= idx < len(cur):
            cur[idx] = value
    elif isinstance(cur, dict):
        cur[leaf] = value


def rehydrate_spec_assets(
    spec: dict[str, Any],
    assets_manifest: dict[str, Any] | None,
) -> dict[str, Any]:
    """Restores cached binary assets from assets_manifest paths into a deep copy of spec."""
    rehydrated = copy.deepcopy(spec) if isinstance(spec, dict) else {}
    if not isinstance(assets_manifest, dict):
        return rehydrated

    for key, entry in assets_manifest.items():
        if not key.startswith("blob:") or not isinstance(entry, dict):
            continue
        blob_path = str(entry.get("path") or "").strip()
        if not blob_path or not Path(blob_path).is_file():
            continue
        try:
            _set_nested_path(rehydrated, key[5:], Path(blob_path).read_bytes())
        except Exception:
            continue
    return rehydrated


def parse_ordinal_index(text: str, total: int) -> int | None:
    """Parses 1-based Russian/English ordinal or number into a 0-based index in [0, total)."""
    if total <= 0:
        return None
    low = str(text or "").lower()

    if any(w in low for w in ("последн", "финальн", "concluding", "last scene", "last slide")):
        return total - 1

    # Numeric patterns (e.g. "3-й слайд", "слайд 3", "сцену №2", "#2", "slide 4")
    m_num = re.search(
        r"(?:№|#|\b)(\d{1,2})\s*(?:-[йяюео]\w*)?\s*(?:слайд|сцен|глав|раздел|пункт|slide|scene|chapter)?",
        low,
    )
    if not m_num:
        m_num = re.search(
            r"(?:слайд|сцен|глав|раздел|пункт|slide|scene|chapter)[а-я]*\s*(?:№|#)?\s*(\d{1,2})\b",
            low,
        )
    if m_num:
        idx = int(m_num.group(1)) - 1
        if 0 <= idx < total:
            return idx

    for stem, idx in _ORDINAL_STEMS:
        if re.search(rf"\b{re.escape(stem)}[а-яa-z]*\b", low):
            if 0 <= idx < total:
                return idx

    return None


def infer_target_artifact_type(instruction: str) -> str | None:
    """Infers the most likely artifact_type from a surgical edit instruction."""
    low = str(instruction or "").lower()
    if any(w in low for w in ("слайд", "презентац", "pptx")):
        return "presentation"
    if any(w in low for w in ("сцен", "видео", "ролик", "субтитр", "музык", "bgm", "9:16", "16:9")):
        return "video"
    if any(w in low for w in ("аудио", "подкаст", "mp3")):
        return "audio"
    if any(w in low for w in ("документ", "docx", "ворд", "word", "html", "таблиц", "xlsx")):
        return "document"
    if any(w in low for w in ("конспект", "пособи", "учебник", "глав", "раздел", "pdf")):
        return "handbook_or_document"
    if any(w in low for w in ("голос", "озвуч")):
        return "voice_capable"
    if any(w in low for w in ("картинк", "схем", "график", "иллюстрац")):
        return "image"
    return None


def parse_edit_command(instruction: str) -> dict[str, Any]:
    """Classifies edit instruction into history / rollback / surgical edit."""
    clean = str(instruction or "").strip()
    low = clean.lower()

    m_art = re.search(r"\b(art_[0-9a-f]{8,16})\b", low)
    explicit_id = m_art.group(1) if m_art else ""

    if any(
        w in low
        for w in (
            "история версий",
            "историю версий",
            "истории версий",
            "покажи версии",
            "какие версии",
            "список версий",
            "версии артефакт",
        )
    ):
        return {"operation": "history", "artifact_id": explicit_id, "rollback_version": None}

    if any(
        w in low
        for w in (
            "откати",
            "откатить",
            "верни прошлую",
            "верни предыдущую",
            "верни версию",
            "вернуть версию",
            "отмени последнюю правку",
            "отмени правку",
            "rollback",
        )
    ):
        m_ver = re.search(r"(?:верси[юяи]|v)\s*#?(\d{1,3})\b", low)
        target_ver = int(m_ver.group(1)) if m_ver else None
        return {"operation": "rollback", "artifact_id": explicit_id, "rollback_version": target_ver}

    return {"operation": "edit", "artifact_id": explicit_id, "rollback_version": None}


def resolve_target_artifact(
    user_id: str,
    instruction: str,
    explicit_artifact_id: str = "",
) -> artifact_store.ArtifactRecord | None:
    """Resolves which versioned artifact the user wants to inspect, roll back, or edit."""
    eff_user = str(user_id or "default_user").strip() or "default_user"
    parsed = parse_edit_command(instruction)
    art_id = str(explicit_artifact_id or parsed.get("artifact_id") or "").strip()
    if art_id:
        return artifact_store.get_artifact(art_id, user_id=eff_user)

    inferred = infer_target_artifact_type(instruction)
    if inferred == "voice_capable":
        recent = artifact_store.list_user_artifacts(eff_user, limit=10)
        for item in recent:
            if item.artifact_type in ("video", "audio"):
                return item
    elif inferred == "handbook_or_document":
        recent = artifact_store.list_user_artifacts(eff_user, limit=10)
        for item in recent:
            if item.artifact_type in ("handbook", "document"):
                return item
    elif inferred:
        cand_id = session_context.resolve_target_artifact_id(eff_user, inferred)
        if cand_id:
            found = artifact_store.get_artifact(cand_id, user_id=eff_user)
            if found:
                return found

    latest_id = session_context.resolve_target_artifact_id(eff_user)
    if latest_id:
        found = artifact_store.get_artifact(latest_id, user_id=eff_user)
        if found:
            return found

    return artifact_store.get_latest_artifact_for_user(eff_user)


def _format_artifact_history(
    art: artifact_store.ArtifactRecord, user_id: str
) -> ArtifactEditResult:
    versions = artifact_store.list_artifact_versions(art.artifact_id, user_id=user_id)
    lines = [
        f"🕒 **История версий: {art.title or art.artifact_type}** (`{art.artifact_id}`)",
        f"• Текущая активная версия: **v{art.current_version}**",
        "",
    ]
    for v in versions:
        marker = " ✅ *(активна)*" if v.version_num == art.current_version else ""
        note = v.edit_instruction or "Первичная генерация"
        lines.append(f"• **v{v.version_num}**{marker} — {note}")
    lines.append("\n💡 Напиши `Верни версию 1` или новую правку, чтобы изменить активную версию.")
    return ArtifactEditResult(
        artifact_id=art.artifact_id,
        artifact_type=art.artifact_type,
        version_num=art.current_version,
        title=art.title,
        summary_text="\n".join(lines),
        output_format="text",
        metadata={
            "artifact_id": art.artifact_id,
            "version_num": art.current_version,
            "format": "text",
        },
    )


def _extract_edit_payload_clause(instruction: str) -> str:
    cleaned = str(instruction or "").strip()
    if ":" in cleaned:
        _, right = cleaned.split(":", 1)
        if len(right.strip()) >= 3:
            return right.strip()
    stripped = re.sub(
        r"^(?:переделай|пересними|измени|обнови|поменяй|отредактируй|исправь|добавь|дополни|сократи)\s+"
        r"(?:(?:[0-9]+(?:-[йяюео]\w*)?|перв[а-я]*|втор[а-я]*|трет[а-я]*|четверт[а-я]*|пят[а-я]*|последн[а-я]*)\s+)?"
        r"(?:слайд[а-я]*|сцен[а-я]*|конспект[а-я]*|документ[а-я]*|презентац[а-я]*|видео[а-я]*|голос[а-я]*)\s*"
        r"(?:на\s+|про\s+|и\s+)?",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip(" :.,;!?")
    return stripped or cleaned


def _detect_requested_voice(instruction: str, current_voice: str = "") -> str | None:
    low = str(instruction or "").lower()
    if not any(w in low for w in ("голос", "озвуч", "диктор", "voice")):
        return None
    if any(w in low for w in ("женск", "светлан", "девушк", "female", "woman")):
        if any(w in low for w in ("англ", "english", "en")):
            return voice_tts.resolve_voice("en_female")
        if any(w in low for w in ("казах", "қазақ", "kz", "kk")):
            return voice_tts.resolve_voice("kk_female")
        return voice_tts.resolve_voice("ru_female")
    if any(w in low for w in ("мужск", "дмитр", "мужчин", "male", "man")):
        if any(w in low for w in ("англ", "english", "en")):
            return voice_tts.resolve_voice("en_male")
        if any(w in low for w in ("казах", "қазақ", "kz", "kk")):
            return voice_tts.resolve_voice("kk_male")
        return voice_tts.resolve_voice("ru_male")
    if any(w in low for w in ("англ", "english")):
        return voice_tts.resolve_voice("en_female")
    if any(w in low for w in ("казах", "қазақ")):
        return voice_tts.resolve_voice("kk_female")
    # Generic "смени голос" -> flip male <-> female
    cur = str(current_voice or voice_tts.DEFAULT_VOICE)
    if "Svetlana" in cur or "Emma" in cur or "Aigul" in cur:
        return voice_tts.DEFAULT_VOICE
    return voice_tts.FEMALE_VOICE


async def _edit_video_artifact(
    art: artifact_store.ArtifactRecord,
    user_id: str,
    instruction: str,
    on_status=None,
) -> ArtifactEditResult:
    from app.video_orchestrator import generate_video_artifact

    ver = art.latest_version
    if not ver or not ver.spec:
        raise ValueError(f"Artifact {art.artifact_id} has no editable video spec")

    spec = VideoProjectSpec(**ver.spec)
    low = instruction.lower()
    changes: list[str] = []

    new_voice = _detect_requested_voice(instruction, spec.voice)
    if new_voice and new_voice != spec.voice:
        spec.voice = new_voice
        changes.append(f"голос → `{new_voice}`")

    if any(w in low for w in ("убери субтитр", "выключи субтитр", "без субтитр")):
        spec.subtitle_style = "none"
        changes.append("субтитры отключены")
    elif any(w in low for w in ("включи субтитр", "добавь субтитр")):
        spec.subtitle_style = "bold_reels" if spec.aspect_ratio == "9:16" else "clean_modern"
        changes.append("субтитры включены")

    if any(w in low for w in ("убери музык", "без музык", "выключи музык")):
        spec.bgm_mood = "none"
        changes.append("фоновая музыка отключена")

    if any(w in low for w in ("9:16", "вертикаль", "reels", "shorts")):
        spec.aspect_ratio = "9:16"
        changes.append("формат → `9:16`")
    elif any(w in low for w in ("16:9", "горизонталь", "youtube")):
        spec.aspect_ratio = "16:9"
        changes.append("формат → `16:9`")

    if any(w in low for w in ("светл", "бел")):
        spec.palette_theme = "academic_light"
        changes.append("тема → светлая")
    elif any(w in low for w in ("темн", "тёмн", "ночн")):
        spec.palette_theme = "dark_editorial"
        changes.append("тема → тёмная")

    mentions_scene = any(w in low for w in ("сцен", "scene", "фрагмент", "кадр"))
    is_delete_scene = mentions_scene and any(w in low for w in ("удали", "убери"))
    is_add_scene = mentions_scene and any(w in low for w in ("добавь сцен", "новую сцен"))

    if is_delete_scene and len(spec.scenes) > 2:
        idx = parse_ordinal_index(instruction, len(spec.scenes))
        if idx is not None:
            removed = spec.scenes.pop(idx)
            changes.append(f"удалена сцена `{removed.scene_id}`")
    elif is_add_scene and len(spec.scenes) < 14:
        clause = _extract_edit_payload_clause(instruction)
        new_id = f"s{len(spec.scenes) + 1}"
        while any(s.scene_id == new_id for s in spec.scenes):
            new_id = f"{new_id}_new"
        new_scene = VideoSceneSpec(
            scene_id=new_id,
            role="explain",
            title=clause[:56],
            narration_text=clause
            if len(clause.split()) >= 3
            else f"Дополнительно разберём: {clause}.",
            on_screen_points=[clause[:60]],
            visual_mode="motion_slide",
        )
        spec.scenes.append(new_scene)
        changes.append(f"добавлена сцена `{new_id}`")
    elif mentions_scene or (not changes):
        idx = parse_ordinal_index(instruction, len(spec.scenes))
        if idx is None and mentions_scene:
            idx = 1 if len(spec.scenes) > 1 else 0
        if idx is not None:
            cur_scene = spec.scenes[idx]
            updated_scene: VideoSceneSpec | None = None
            clause = _extract_edit_payload_clause(instruction)

            if os.getenv("KNOWLY_OFFLINE") != "1":
                try:
                    updated_scene = await ai_router.chat_structured(
                        VideoSceneSpec,
                        f"CURRENT SCENE JSON:\n{cur_scene.model_dump_json()}\n\nUSER EDIT INSTRUCTION: {instruction}\n"
                        "Return the updated VideoSceneSpec keeping scene_id unchanged.",
                        system_prompt=(
                            "You surgically update a single video scene based on the user's instruction. "
                            "Keep scene_id identical and narration natural without markdown."
                        ),
                        temperature=0.2,
                        max_tokens=1024,
                    )
                    updated_scene.scene_id = cur_scene.scene_id
                except Exception as exc:
                    _log.debug("LLM single-scene rewrite fallback: %s", exc)
                    updated_scene = None

            if updated_scene is None:
                updated_scene = cur_scene.model_copy(deep=True)
                if any(w in low for w in ("сократи", "короче")):
                    words = cur_scene.narration_text.split()
                    if len(words) > 6:
                        updated_scene.narration_text = (
                            " ".join(words[: max(5, len(words) // 2)]).rstrip(",;") + "."
                        )
                else:
                    updated_scene.title = clause[:64] or cur_scene.title
                    updated_scene.narration_text = (
                        clause
                        if len(clause.split()) >= 3
                        else f"{clause}. {cur_scene.narration_text}"
                    )
                    if updated_scene.visual_mode == "motion_svg":
                        updated_scene.svg_nodes = [
                            p.strip() for p in re.split(r"[,;и]+", clause) if len(p.strip()) >= 2
                        ][:4] or [clause[:45]]
                    else:
                        updated_scene.on_screen_points = [
                            clause[:58],
                            *cur_scene.on_screen_points[:2],
                        ]
                    if updated_scene.visual_mode in ("ai_image", "ai_video", "verified_media"):
                        updated_scene.visual_prompt = f"{spec.topic}: {clause}"

            spec.scenes[idx] = updated_scene
            changes.append(f"обновлена сцена #{idx + 1} (`{cur_scene.scene_id}`)")

    quality = "fast"
    if isinstance(ver.metadata, dict):
        w = int(ver.metadata.get("width") or 1280)
        if w >= 1920 or int(ver.metadata.get("height") or 720) >= 1920:
            quality = "hd"

    async def _progress(stage: str, pct: int) -> None:
        if on_status is None:
            return
        try:
            maybe = on_status(
                f"🎬 Пересобираю видео (v{art.current_version + 1}, этап {stage}, {pct}%)..."
            )
            if hasattr(maybe, "__await__"):
                await maybe
        except Exception:
            pass

    vid_res = await generate_video_artifact(
        user_id=user_id,
        spec=spec,
        quality=quality,
        max_size_mb=45.0,
        existing_artifact_id=art.artifact_id,
        edit_instruction=instruction,
        progress_callback=_progress if on_status else None,
    )
    mp4_bytes = Path(vid_res.output_path).read_bytes()
    slug = translit(vid_res.title)[:42] or "Knowly_Video"
    filename = f"Knowly_{slug}_v{vid_res.version_num}.mp4"
    dur_sec = max(1, round(vid_res.duration_ms / 1000.0))

    reused_info = (
        f"• Переиспользовано из кэша узлов: **{len(vid_res.reused_nodes)}** (`{', '.join(vid_res.reused_nodes[:6])}`)"
        if vid_res.reused_nodes
        else "• Все сцены пересобраны"
    )
    summary = "\n".join(
        [
            f"🎬 **Видео обновлено: {vid_res.title}** (`{art.artifact_id}`, `v{vid_res.version_num}`)",
            f"• Правка: {', '.join(changes) if changes else instruction}",
            f"• Длительность: **{dur_sec} сек** (`{vid_res.aspect_ratio}`, {vid_res.width}×{vid_res.height})",
            reused_info,
        ]
    )
    return ArtifactEditResult(
        artifact_id=art.artifact_id,
        artifact_type="video",
        version_num=vid_res.version_num,
        title=vid_res.title,
        summary_text=summary,
        file_bytes=mp4_bytes,
        filename=filename,
        output_format="mp4",
        reused_nodes=vid_res.reused_nodes,
        metadata={
            "format": "mp4",
            "artifact_id": art.artifact_id,
            "version_num": vid_res.version_num,
            "width": vid_res.width,
            "height": vid_res.height,
            "duration_sec": dur_sec,
            "reused_nodes": vid_res.reused_nodes,
            "qa_report": vid_res.qa_report,
            "topic": vid_res.title,
        },
    )


async def _edit_presentation_artifact(
    art: artifact_store.ArtifactRecord,
    user_id: str,
    instruction: str,
    on_status=None,
) -> ArtifactEditResult:
    from app.presentation_generator import export_presentation_pdf, generate_presentation

    ver = art.latest_version
    if not ver or not ver.spec:
        raise ValueError(f"Artifact {art.artifact_id} has no editable presentation spec")

    if on_status:
        try:
            await on_status(f"📊 Точечно обновляю презентацию «{art.title}»...")
        except Exception:
            pass

    rehydrated = rehydrate_spec_assets(ver.spec, ver.assets_manifest)
    slides: list[dict[str, Any]] = [
        dict(s) for s in (rehydrated.get("slides") or []) if isinstance(s, dict)
    ]
    prev_slide_nodes = {f"slide:{i}": _slide_hash_payload(sl) for i, sl in enumerate(slides)}

    low = instruction.lower()
    changes: list[str] = []

    if any(w in low for w in ("темн", "тёмн")):
        rehydrated["theme"] = "dark_slate"
        rehydrated.pop("primary_hex", None)
        changes.append("тема → `dark_slate`")
    elif any(w in low for w in ("светл", "бел", "академич")):
        rehydrated["theme"] = "academic_textbook"
        rehydrated.pop("primary_hex", None)
        changes.append("тема → `academic_textbook`")

    is_delete = any(w in low for w in ("удали", "убери")) and "слайд" in low
    is_add = any(w in low for w in ("добавь слайд", "новый слайд"))

    if is_delete and len(slides) > 2:
        idx = parse_ordinal_index(instruction, len(slides))
        if idx is not None:
            slides.pop(idx)
            changes.append(f"удалён слайд #{idx + 1}")
    elif is_add:
        clause = _extract_edit_payload_clause(instruction)
        slides.append(
            {
                "slide_type": "content",
                "title": clause[:70] or "Дополнительный слайд",
                "bullets": [clause[:90], "Ключевые выводы по теме"],
                "speaker_notes": clause,
            }
        )
        changes.append(f"добавлен слайд #{len(slides)}")
    elif slides and ("слайд" in low or not changes):
        idx = parse_ordinal_index(instruction, len(slides))
        if idx is None:
            idx = 1 if len(slides) > 1 else 0
        target_slide = copy.deepcopy(slides[idx])
        clause = _extract_edit_payload_clause(instruction)

        patched_slide: dict[str, Any] | None = None
        if os.getenv("KNOWLY_OFFLINE") != "1":
            try:
                raw_json = await ai_router.chat_plain(
                    "Return ONLY a JSON object representing the updated slide dict.\n"
                    f"CURRENT SLIDE:\n{json.dumps(_slide_hash_payload(target_slide), ensure_ascii=False)}\n\n"
                    f"USER EDIT: {instruction}",
                    system_prompt="You surgically edit a single PowerPoint slide JSON object. Keep slide_type unless asked.",
                    temperature=0.2,
                    max_tokens=1024,
                )
                m = re.search(r"\{[\s\S]*\}", raw_json or "")
                if m:
                    cand = json.loads(m.group(0))
                    if isinstance(cand, dict) and cand.get("title"):
                        # Preserve original image_bytes if not explicitly replaced
                        if target_slide.get("image_bytes"):
                            cand["image_bytes"] = target_slide["image_bytes"]
                        patched_slide = cand
            except Exception:
                patched_slide = None

        if patched_slide is None:
            patched_slide = target_slide
            if any(w in low for w in ("сократи", "короче")):
                bullets = list(patched_slide.get("bullets") or patched_slide.get("items") or [])
                if bullets:
                    patched_slide["bullets"] = bullets[:2]
            else:
                if "title" in patched_slide:
                    patched_slide["title"] = clause[:75]
                existing_bullets = list(patched_slide.get("bullets") or [])
                patched_slide["bullets"] = [clause[:100], *existing_bullets[:2]]
                patched_slide["speaker_notes"] = clause

        slides[idx] = patched_slide
        changes.append(f"обновлён слайд #{idx + 1}")
    elif not slides:
        # Legacy summary-based deck without polymorphic slides list
        clause = _extract_edit_payload_clause(instruction)
        rehydrated["summary"] = clause if clause else rehydrated.get("summary", "")
        changes.append("обновлено содержание слайд-дека")

    if slides:
        rehydrated["slides"] = slides

    next_slide_nodes = {f"slide:{i}": _slide_hash_payload(sl) for i, sl in enumerate(slides)}
    diff = artifact_store.compute_dirty_nodes(prev_slide_nodes, next_slide_nodes)

    fmt = str((ver.metadata or {}).get("format") or rehydrated.get("format") or "pptx").lower()
    if fmt == "presentation_pdf":
        file_bytes = await asyncio.to_thread(export_presentation_pdf, rehydrated, None)
        out_fmt = "pdf"
        ext = "pdf"
    else:
        file_bytes = await asyncio.to_thread(generate_presentation, rehydrated, None)
        out_fmt = "pptx"
        ext = "pptx"

    clean_spec, manifest = sanitize_spec_for_storage(rehydrated)
    title = str(rehydrated.get("title") or art.title or "Презентация")
    slug = translit(title)[:42] or "Prezentatsiya"
    next_ver_num = art.current_version + 1
    filename = f"Prezentatsiya_{slug}_v{next_ver_num}.{ext}"

    ver_rec = artifact_store.append_version(
        artifact_id=art.artifact_id,
        user_id=user_id,
        edit_instruction=instruction,
        spec=clean_spec,
        assets_manifest=manifest,
        output_bytes=file_bytes,
        output_filename=filename,
        output_mime=_FORMAT_TO_MIME.get(fmt, _FORMAT_TO_MIME["pptx"]),
        metadata={
            **(ver.metadata or {}),
            "format": fmt,
            "reused_nodes": diff.unchanged_nodes,
            "dirty_nodes": diff.dirty_nodes,
        },
        title=title,
    )

    reused_line = (
        f"• Неизменённых слайдов сохранено: **{len(diff.unchanged_nodes)}**"
        if diff.unchanged_nodes
        else "• Слайды обновлены"
    )
    summary = "\n".join(
        [
            f"📊 **Презентация обновлена: {title}** (`{art.artifact_id}`, `v{ver_rec.version_num}`)",
            f"• Правка: {', '.join(changes) if changes else instruction}",
            reused_line,
        ]
    )
    return ArtifactEditResult(
        artifact_id=art.artifact_id,
        artifact_type="presentation",
        version_num=ver_rec.version_num,
        title=title,
        summary_text=summary,
        file_bytes=file_bytes,
        filename=filename,
        output_format=out_fmt,
        reused_nodes=diff.unchanged_nodes,
        dirty_nodes=diff.dirty_nodes,
        metadata={
            "format": out_fmt,
            "artifact_id": art.artifact_id,
            "version_num": ver_rec.version_num,
            "reused_nodes": diff.unchanged_nodes,
            "dirty_nodes": diff.dirty_nodes,
            "topic": title,
        },
    )


async def _edit_document_or_handbook_artifact(
    art: artifact_store.ArtifactRecord,
    user_id: str,
    instruction: str,
    on_status=None,
) -> ArtifactEditResult:
    from app.document_export import export_docx, export_html
    from app.presentation_generator import export_presentation_pdf
    from app.sheets_generator import export_xlsx

    ver = art.latest_version
    if not ver or not ver.spec:
        raise ValueError(f"Artifact {art.artifact_id} has no editable document spec")

    if on_status:
        try:
            await on_status(f"📝 Обновляю материал «{art.title}»...")
        except Exception:
            pass

    rehydrated = rehydrate_spec_assets(ver.spec, ver.assets_manifest)
    low = instruction.lower()
    summary_text = str(rehydrated.get("summary") or rehydrated.get("summary_text") or "")
    takeaways = list(rehydrated.get("key_takeaways") or [])
    clause = _extract_edit_payload_clause(instruction)

    if any(w in low for w in ("сократи", "короче", "кратк", "ужми")):
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", summary_text) if s.strip()]
        if len(sentences) > 2:
            keep = max(2, len(sentences) // 2)
            summary_text = " ".join(sentences[:keep])
        elif len(summary_text) > 160:
            summary_text = summary_text[: max(120, len(summary_text) // 2)].rsplit(" ", 1)[0] + "."
        if takeaways:
            takeaways = takeaways[:3]
        edit_label = "сокращено содержание и ключевые выводы"
    elif any(w in low for w in ("добавь", "дополни", "расширь", "пример")):
        summary_text = f"{summary_text}\n\nДополнение: {clause}".strip()
        takeaways.append(clause[:110])
        edit_label = f"добавлен материал: {clause[:60]}"
    else:
        summary_text = f"{clause}\n\n{summary_text}".strip() if summary_text else clause
        edit_label = f"обновлён текст по правке: {clause[:60]}"

    rehydrated["summary"] = summary_text
    if "summary_text" in rehydrated:
        rehydrated["summary_text"] = summary_text
    if takeaways:
        rehydrated["key_takeaways"] = takeaways

    fmt = str((ver.metadata or {}).get("format") or rehydrated.get("format") or "").lower()
    if not fmt:
        fmt = "pdf" if art.artifact_type == "handbook" else "docx"

    title = str(rehydrated.get("title") or art.title or "Конспект")
    slug = translit(title)[:42] or "Konspekt"
    next_ver_num = art.current_version + 1

    if fmt == "docx":
        file_bytes = await asyncio.to_thread(export_docx, rehydrated, None)
        ext = "docx"
    elif fmt == "html":
        html_str = await asyncio.to_thread(export_html, rehydrated, None)
        file_bytes = html_str.encode("utf-8")
        ext = "html"
    elif fmt == "xlsx":
        table_type = str(
            rehydrated.get("table_type") or (ver.metadata or {}).get("table_type") or "auto"
        )
        file_bytes = await asyncio.to_thread(export_xlsx, rehydrated, table_type=table_type)
        ext = "xlsx"
    else:
        if os.getenv("KNOWLY_OFFLINE") != "1":
            try:
                from app.handbook_pipeline import generate_complete_handbook_pipeline

                pipe_res = await generate_complete_handbook_pipeline(
                    topic=title,
                    subject=str(rehydrated.get("subject") or "Естествознание"),
                    grade=int(rehydrated.get("grade") or 10),
                    language=str(rehydrated.get("language") or "ru"),
                    teacher_context=f"Правка к конспекту: {instruction}\nРезюме: {summary_text[:1200]}",
                    on_status=on_status,
                )
                file_bytes = pipe_res[0] if isinstance(pipe_res, tuple) else pipe_res
            except Exception:
                file_bytes = await asyncio.to_thread(export_presentation_pdf, rehydrated, None)
        else:
            file_bytes = await asyncio.to_thread(export_presentation_pdf, rehydrated, None)
        ext = "pdf"

    clean_spec, manifest = sanitize_spec_for_storage(rehydrated)
    filename = f"Konspekt_{slug}_v{next_ver_num}.{ext}"
    ver_rec = artifact_store.append_version(
        artifact_id=art.artifact_id,
        user_id=user_id,
        edit_instruction=instruction,
        spec=clean_spec,
        assets_manifest=manifest,
        output_bytes=file_bytes,
        output_filename=filename,
        output_mime=_FORMAT_TO_MIME.get(ext, "application/octet-stream"),
        metadata={**(ver.metadata or {}), "format": ext},
        title=title,
    )

    return ArtifactEditResult(
        artifact_id=art.artifact_id,
        artifact_type=art.artifact_type,
        version_num=ver_rec.version_num,
        title=title,
        summary_text=(
            f"📝 **Документ обновлён: {title}** (`{art.artifact_id}`, `v{ver_rec.version_num}`)\n"
            f"• Правка: {edit_label}"
        ),
        file_bytes=file_bytes,
        filename=filename,
        output_format=ext,
        metadata={
            "format": ext,
            "artifact_id": art.artifact_id,
            "version_num": ver_rec.version_num,
            "topic": title,
        },
    )


async def _edit_audio_artifact(
    art: artifact_store.ArtifactRecord,
    user_id: str,
    instruction: str,
    on_status=None,
) -> ArtifactEditResult:
    ver = art.latest_version
    if not ver or not ver.spec:
        raise ValueError(f"Artifact {art.artifact_id} has no editable audio spec")

    if on_status:
        try:
            await on_status(f"🎧 Переозвучиваю аудио-урок «{art.title}»...")
        except Exception:
            pass

    spec = copy.deepcopy(ver.spec)
    cur_voice = str(spec.get("voice") or voice_tts.DEFAULT_VOICE)
    new_voice = _detect_requested_voice(instruction, cur_voice) or cur_voice
    spec["voice"] = new_voice

    title = str(spec.get("title") or art.title or "Аудио-урок")
    summary = str(spec.get("summary") or spec.get("summary_text") or title)
    if any(w in instruction.lower() for w in ("сократи", "короче")):
        summary = " ".join(summary.split()[:45])

    if os.getenv("KNOWLY_OFFLINE") == "1":
        with tempfile.TemporaryDirectory() as tmpdir:
            wav_p = Path(tmpdir) / "audio_edit.wav"
            ffmpeg_engine.generate_silence_audio(wav_p, 1500)
            audio_bytes = wav_p.read_bytes()
    else:
        raw_formulas = spec.get("formulas") or []
        norm_formulas = [
            {"name": "", "formula": str(f), "notes": ""} if not isinstance(f, dict) else f
            for f in raw_formulas
        ]
        audio_bytes = await voice_tts.generate_study_note_audio(
            title,
            summary,
            formulas=norm_formulas or None,
            voice=new_voice,
        )

    next_ver_num = art.current_version + 1
    slug = translit(title)[:42] or "Audio_Konspekt"
    filename = f"Audio_{slug}_v{next_ver_num}.mp3"

    ver_rec = artifact_store.append_version(
        artifact_id=art.artifact_id,
        user_id=user_id,
        edit_instruction=instruction,
        spec=spec,
        assets_manifest=ver.assets_manifest,
        output_bytes=audio_bytes,
        output_filename=filename,
        output_mime="audio/mpeg",
        metadata={**(ver.metadata or {}), "format": "audio", "voice": new_voice},
        title=title,
    )
    return ArtifactEditResult(
        artifact_id=art.artifact_id,
        artifact_type="audio",
        version_num=ver_rec.version_num,
        title=title,
        summary_text=(
            f"🎧 **Аудио-урок обновлён: {title}** (`{art.artifact_id}`, `v{ver_rec.version_num}`)\n"
            f"• Голос: `{new_voice}`"
        ),
        file_bytes=audio_bytes,
        filename=filename,
        output_format="mp3",
        metadata={
            "format": "audio",
            "artifact_id": art.artifact_id,
            "version_num": ver_rec.version_num,
            "voice": new_voice,
            "topic": title,
        },
    )


async def edit_artifact_surgically(
    user_id: str,
    instruction: str,
    *,
    artifact_id: str = "",
    on_status=None,
) -> ArtifactEditResult:
    """Universal entrypoint for surgical Dirty-Node edits, version listing, and rollbacks."""
    eff_user = str(user_id or "default_user").strip() or "default_user"
    parsed = parse_edit_command(instruction)
    art = resolve_target_artifact(eff_user, instruction, explicit_artifact_id=artifact_id)
    if not art:
        return ArtifactEditResult(
            artifact_id="",
            artifact_type="unknown",
            version_num=0,
            title="",
            summary_text=(
                "🤔 Пока не нашёл ни одного сохранённого результата для редактирования.\n"
                "Сначала создай конспект, презентацию, аудио или видео — и затем напиши, что именно нужно поправить!"
            ),
            output_format="text",
        )

    if parsed["operation"] == "history":
        return _format_artifact_history(art, eff_user)

    if parsed["operation"] == "rollback":
        target_ver = parsed.get("rollback_version")
        if target_ver is None:
            target_ver = max(1, art.current_version - 1)
        if art.current_version <= 1 and target_ver == 1:
            return ArtifactEditResult(
                artifact_id=art.artifact_id,
                artifact_type=art.artifact_type,
                version_num=art.current_version,
                title=art.title,
                summary_text=f"ℹ️ Артефакт «{art.title}» (`{art.artifact_id}`) сейчас на первой версии `v1`.",
                output_format="text",
                metadata={"artifact_id": art.artifact_id, "version_num": 1, "format": "text"},
            )

        ver_rec = artifact_store.rollback_artifact(art.artifact_id, eff_user, int(target_ver))
        file_bytes: bytes | None = None
        filename = ""
        if ver_rec.output_file_path and Path(ver_rec.output_file_path).is_file():
            file_bytes = Path(ver_rec.output_file_path).read_bytes()
            filename = Path(ver_rec.output_file_path).name

        ext = _MIME_TO_EXT.get(ver_rec.output_mime, Path(filename).suffix.lstrip(".") or "text")
        return ArtifactEditResult(
            artifact_id=art.artifact_id,
            artifact_type=art.artifact_type,
            version_num=ver_rec.version_num,
            title=art.title,
            summary_text=(
                f"⏪ **Откат выполнен: {art.title}** (`{art.artifact_id}`)\n"
                f"• Создана версия **v{ver_rec.version_num}** на базе **v{target_ver}**."
            ),
            file_bytes=file_bytes,
            filename=filename,
            output_format=ext if file_bytes else "text",
            metadata={
                "artifact_id": art.artifact_id,
                "version_num": ver_rec.version_num,
                "rolled_back_from_version": int(target_ver),
                "format": ext if file_bytes else "text",
                "topic": art.title,
                **(
                    {
                        "width": ver_rec.metadata.get("width"),
                        "height": ver_rec.metadata.get("height"),
                        "duration_sec": (
                            max(1, round(int(ver_rec.metadata["duration_ms"]) / 1000.0))
                            if ver_rec.metadata.get("duration_ms")
                            else None
                        ),
                    }
                    if ext == "mp4" and isinstance(ver_rec.metadata, dict)
                    else {}
                ),
            },
        )

    if art.artifact_type == "video":
        return await _edit_video_artifact(art, eff_user, instruction, on_status=on_status)
    if art.artifact_type == "presentation":
        return await _edit_presentation_artifact(art, eff_user, instruction, on_status=on_status)
    if art.artifact_type in ("handbook", "document"):
        return await _edit_document_or_handbook_artifact(
            art, eff_user, instruction, on_status=on_status
        )
    if art.artifact_type == "audio":
        return await _edit_audio_artifact(art, eff_user, instruction, on_status=on_status)

    return _format_artifact_history(art, eff_user)
