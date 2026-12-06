"""app/video_orchestrator.py - Audio-First Hybrid Video Pipeline Orchestrator (16:9 & 9:16)."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import uuid
import wave
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app import artifact_store, ffmpeg_engine, video_ai_provider, video_audio_assets, voice_tts
from app.ai_router import ai_router
from app.video_scene_renderer import PlaywrightSceneRenderer, render_scene_clip
from app.video_schema import (
    VIDEO_PALETTES,
    VideoProjectSpec,
    VideoSceneSpec,
    detect_video_intent_defaults,
    resolve_dimensions,
)

_log = logging.getLogger("knowly.video_orchestrator")


@dataclass
class VideoGenerationResult:
    artifact_id: str
    version_num: int
    output_path: str
    title: str
    style: str
    aspect_ratio: str
    duration_ms: int
    width: int
    height: int
    file_size_bytes: int
    scene_count: int
    subtitles_srt_path: str = ""
    subtitles_ass_path: str = ""
    spec: dict[str, Any] = field(default_factory=dict)
    assets_manifest: dict[str, Any] = field(default_factory=dict)
    qa_report: dict[str, Any] = field(default_factory=dict)
    media_attributions: list[str] = field(default_factory=list)
    reused_nodes: list[str] = field(default_factory=list)


def _node_cache_dir() -> Path:
    d = artifact_store.get_artifact_storage_root() / "nodes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _clean_topic_title(prompt: str) -> str:
    text = re.sub(r"\s+", " ", str(prompt or "").strip())
    stripped = re.sub(
        r"^(?:сделай|создай|сгенерируй|собери|подготовь|нарисуй)\s+"
        r"(?:мне\s+)?(?:обучающ(?:ее|ий)|кратк(?:ое|ий)|рекламн(?:ое|ый)|анимационн(?:ое|ый))?\s*"
        r"(?:видео|ролик|reels|shorts|обзор)\s*(?:про|о|об|по теме|на тему)?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip(" .,:;\"'«»")
    return (stripped or text or "Учебный видеоролик")[:110]


def _build_deterministic_storyboard(
    prompt: str,
    defaults: dict[str, Any],
    voice: str,
) -> VideoProjectSpec:
    """Builds a clean topic-derived storyboard without injecting unrelated fallback subjects."""
    topic = _clean_topic_title(prompt)
    lang = str(defaults["language"])
    style = str(defaults["style"])
    pause = int(defaults["default_pause_ms"])
    clauses = [
        c.strip() for c in re.split(r"[.!?\n;]+", str(prompt or "").strip()) if len(c.strip()) >= 4
    ]
    focus_a = clauses[0][:70] if clauses else topic[:70]
    focus_b = clauses[1][:70] if len(clauses) > 1 else f"Ключевые элементы: {topic[:50]}"

    if lang == "en":
        scenes = [
            VideoSceneSpec(
                scene_id="s1",
                role="hook",
                title=topic[:60],
                narration_text=f"Let us explore {topic} clearly and step by step.",
                pause_after_ms=pause,
                visual_mode="motion_slide",
                on_screen_points=[focus_a, "Core intuition and structure"],
                camera_motion="ken_burns_in",
                accent_badge="INTRO",
            ),
            VideoSceneSpec(
                scene_id="s2",
                role="diagram",
                title="How It Works",
                narration_text=f"First, let us break down the main flow behind {topic}.",
                pause_after_ms=pause,
                visual_mode="motion_svg",
                svg_diagram_type="flow",
                svg_nodes=["Input / Context", focus_b[:40], "Result / Takeaway"],
                camera_motion="static",
                accent_badge="STRUCTURE",
            ),
            VideoSceneSpec(
                scene_id="s3",
                role="summary",
                title="Key Takeaway",
                narration_text=f"Remember this core principle whenever you apply {topic}.",
                pause_after_ms=pause,
                visual_mode="motion_slide",
                on_screen_points=[topic[:56], "Save and review this summary"],
                camera_motion="ken_burns_out",
                accent_badge="SUMMARY",
            ),
        ]
    else:
        scenes = [
            VideoSceneSpec(
                scene_id="s1",
                role="hook",
                title=topic[:60],
                narration_text=f"Разберём тему «{topic}» чётко, наглядно и по шагам.",
                pause_after_ms=pause,
                visual_mode="motion_slide",
                on_screen_points=[focus_a, "Главная идея и логика темы"],
                camera_motion="ken_burns_in",
                accent_badge="СТАРТ",
            ),
            VideoSceneSpec(
                scene_id="s2",
                role="diagram",
                title="Ключевой механизм",
                narration_text=f"Посмотрим, из каких этапов складывается {topic} и как они связаны.",
                pause_after_ms=pause,
                visual_mode="motion_svg",
                svg_diagram_type="flow",
                svg_nodes=["Исходные данные", focus_b[:40], "Ключевой результат"],
                camera_motion="static",
                accent_badge="СХЕМА",
            ),
            VideoSceneSpec(
                scene_id="s3",
                role="summary",
                title="Главный вывод",
                narration_text=f"Закрепим суть темы «{topic}» для уверенного применения на практике.",
                pause_after_ms=pause,
                visual_mode="motion_slide",
                on_screen_points=[topic[:56], "Ключевые выводы и повторение"],
                camera_motion="ken_burns_out",
                accent_badge="ИТОГ",
            ),
        ]

    return VideoProjectSpec(
        title=topic,
        topic=topic,
        style=style,  # type: ignore[arg-type]
        aspect_ratio=defaults["aspect_ratio"],
        language=lang,
        voice=voice,
        speech_rate=defaults["speech_rate"],
        bgm_mood=defaults["bgm_mood"],
        bgm_volume=defaults["bgm_volume"],
        subtitle_style=defaults["subtitle_style"],
        crossfade_sec=defaults["crossfade_sec"],
        palette_theme=defaults["palette_theme"],
        scenes=scenes,
    )


async def plan_video_storyboard(
    prompt: str,
    *,
    style: str | None = None,
    aspect_ratio: str | None = None,
    language: str = "",
    voice: str = "",
    target_duration_sec: int = 45,
    user_files_context: str = "",
) -> VideoProjectSpec:
    """Plans a structured multi-scene storyboard aligned with hybrid video policies."""
    defaults = detect_video_intent_defaults(
        prompt,
        style=style,
        aspect_ratio=aspect_ratio,
        language=language,
    )
    resolved_voice = voice_tts.resolve_voice(voice, language=defaults["language"])

    if os.getenv("KNOWLY_OFFLINE") == "1":
        return _build_deterministic_storyboard(prompt, defaults, resolved_voice)

    preferred_modes = ", ".join(defaults["preferred_visual_modes"])
    system_prompt = (
        "You are Knowly's Video Director & Scriptwriter.\n"
        "Generate a valid JSON VideoProjectSpec storyboard strictly focused ONLY on the user's requested topic.\n"
        "Rules:\n"
        f"- Style: {defaults['style']}, Aspect ratio: {defaults['aspect_ratio']}, Language: {defaults['language']}\n"
        f"- Target scene count: ~{defaults['target_scene_count']} scenes, target total duration ~{target_duration_sec}s\n"
        f"- Hybrid visual policy ({defaults['hybrid_policy']}): prefer [{preferred_modes}]\n"
        "- Narration rules: natural spoken sentences WITHOUT markdown (*, #, `, URLs). Keep each scene 1-3 crisp sentences.\n"
        "- On-screen points: short punchy phrases (max 6-8 words each, 2-4 bullets).\n"
        "- For motion_svg scenes, choose svg_diagram_type from: flow, cycle, compare, timeline, metric_cards, axes and provide 2-5 svg_nodes.\n"
        "- For data_chart scenes, fill chart_data with numeric labels & values matching the topic.\n"
        "- For verified_media / ai_image scenes, write a descriptive visual_prompt in English for accurate visual retrieval/generation.\n"
        "- NEVER invent or inject unrelated subjects or placeholder examples."
    )
    user_msg = f"USER REQUEST: {prompt.strip()}"
    if user_files_context:
        user_msg += f"\n\nUSER FILE CONTEXT:\n{user_files_context[:2500]}"

    last_err = ""
    for attempt in range(3):
        retry_note = f"\nPrevious validation error to fix: {last_err}" if last_err else ""
        try:
            spec = await ai_router.chat_structured(
                VideoProjectSpec,
                user_msg + retry_note,
                system_prompt=system_prompt,
                temperature=0.25 if attempt == 0 else 0.1,
                max_tokens=4096,
                role="storyboard",
            )
            # Enforce resolved defaults if caller explicitly forced them
            if style and style in (
                "educational",
                "breakdown",
                "informative",
                "story",
                "motion_graphics",
                "ad",
                "launch_video",
                "entertainment",
            ):
                spec.style = style  # type: ignore[assignment]
            if aspect_ratio in ("16:9", "9:16"):
                spec.aspect_ratio = aspect_ratio  # type: ignore[assignment]
            if voice:
                spec.voice = resolved_voice
            elif not spec.voice:
                spec.voice = resolved_voice
            if not spec.language:
                spec.language = defaults["language"]
            return spec
        except Exception as exc:
            last_err = str(exc)
            _log.warning("plan_video_storyboard attempt %d failed: %s", attempt + 1, exc)

    return _build_deterministic_storyboard(prompt, defaults, resolved_voice)


def _write_offline_speech_wav(path: Path, duration_ms: int) -> None:
    """Creates a clean quiet placeholder WAV with realistic duration for offline tests."""
    sr = 22050
    n_frames = max(1, int(sr * max(0.3, duration_ms / 1000.0)))
    # Silent valid PCM16 WAV (fast, deterministic)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(b"\x00\x00" * n_frames)


async def _synthesize_scene_audio(
    scene: VideoSceneSpec,
    *,
    voice: str,
    speech_rate: str,
    cache_path: Path,
) -> voice_tts.TimedSpeechResult:
    cleaned = voice_tts.clean_markdown_for_speech(scene.narration_text)
    if os.getenv("KNOWLY_OFFLINE") == "1":
        words = [w for w in cleaned.split() if w]
        dur_ms = max(1200, len(words) * 320)
        wav_path = cache_path.with_suffix(".wav")
        _write_offline_speech_wav(wav_path, dur_ms)
        timings = voice_tts._estimate_word_timings(cleaned, dur_ms)
        cues = voice_tts.group_words_into_cues(timings)
        return voice_tts.TimedSpeechResult(
            audio_bytes=wav_path.read_bytes(),
            duration_ms=dur_ms,
            voice=voice,
            text=cleaned,
            word_timings=timings,
            cues=cues,
            boundary_type="offline_estimated",
        )

    eff_rate = str(speech_rate or "+0%").strip()
    if not re.match(r"^[+-]\d+%$", eff_rate):
        eff_rate = "+0%"

    eff_voice = voice_tts.resolve_voice(voice)
    candidates: list[str] = [eff_voice]
    if eff_voice == "ru-RU-DmitryNeural":
        candidates.append("ru-RU-SvetlanaNeural")
    elif eff_voice == "ru-RU-SvetlanaNeural":
        candidates.append("ru-RU-DmitryNeural")
    elif eff_voice.startswith("kk-"):
        alt_kk = "kk-KZ-AigulNeural" if eff_voice != "kk-KZ-AigulNeural" else "kk-KZ-DauletNeural"
        candidates.append(alt_kk)
    if "en-US-EmmaMultilingualNeural" not in candidates:
        candidates.append("en-US-EmmaMultilingualNeural")

    last_err: Exception | None = None
    for idx, cand_voice in enumerate(candidates):
        if idx > 0:
            await asyncio.sleep(0.25)
        try:
            res = await voice_tts.synthesize_speech_with_timings(
                cleaned,
                voice=cand_voice,
                rate=eff_rate,
            )
            if res.audio_bytes:
                mp3_path = cache_path.with_suffix(".mp3")
                mp3_path.write_bytes(res.audio_bytes)
                return res
        except Exception as exc:
            last_err = exc
            _log.warning(
                "TTS synthesis failed for scene %s with voice=%s (%s); trying fallback",
                scene.scene_id,
                cand_voice,
                exc,
            )

    raise RuntimeError(
        f"TTS synthesis failed for scene {scene.scene_id} across {candidates}: {last_err}"
    )


def _audio_node_payload(scene: VideoSceneSpec, spec: VideoProjectSpec) -> dict[str, Any]:
    return {
        "narration_text": scene.narration_text,
        "voice": spec.voice,
        "speech_rate": spec.speech_rate,
    }


def _visual_node_payload(
    scene: VideoSceneSpec,
    spec: VideoProjectSpec,
    *,
    target_dur_sec: float,
    width: int,
    height: int,
) -> dict[str, Any]:
    return {
        "scene": scene.model_dump(exclude={"narration_text", "pause_after_ms"}),
        "palette_theme": spec.palette_theme,
        "language": spec.language,
        "fps": spec.fps,
        "width": width,
        "height": height,
        "target_dur_sec": round(target_dur_sec, 2),
    }


def _reconstruct_timed_speech(
    manifest_entry: dict[str, Any],
    scene: VideoSceneSpec,
    voice: str,
) -> voice_tts.TimedSpeechResult | None:
    cached_path = str(manifest_entry.get("path") or "").strip()
    if not cached_path or not Path(cached_path).is_file():
        return None
    dur_ms = int(manifest_entry.get("duration_ms") or 0)
    raw_words = manifest_entry.get("word_timings") or []
    word_timings = [
        voice_tts.WordTiming(
            text=str(w["text"]),
            start_ms=int(w["start_ms"]),
            end_ms=int(w["end_ms"]),
        )
        for w in raw_words
        if isinstance(w, dict) and w.get("text")
    ]
    cleaned = voice_tts.clean_markdown_for_speech(scene.narration_text)
    if not word_timings and dur_ms > 0:
        word_timings = voice_tts._estimate_word_timings(cleaned, dur_ms)
    cues = voice_tts.group_words_into_cues(word_timings)
    return voice_tts.TimedSpeechResult(
        audio_bytes=b"",
        duration_ms=max(200, dur_ms),
        voice=voice,
        text=cleaned,
        word_timings=word_timings,
        cues=cues,
        boundary_type=str(manifest_entry.get("boundary_type") or "cached"),
    )


async def generate_video_artifact(
    prompt: str = "",
    *,
    user_id: str = "default_user",
    spec: VideoProjectSpec | None = None,
    style: str | None = None,
    aspect_ratio: str | None = None,
    language: str = "",
    voice: str = "",
    quality: str = "hd",
    max_size_mb: float | None = 45.0,
    user_files: list[dict[str, Any]] | None = None,
    existing_artifact_id: str | None = None,
    edit_instruction: str = "",
    ai_video_renderer: Callable[..., Awaitable[Path | None]] | None = None,
    progress_callback: Callable[[str, int], Any] | None = None,
) -> VideoGenerationResult:
    """Runs the end-to-end Audio-First hybrid video pipeline and stores versioned output."""

    async def _notify(stage: str, pct: int) -> None:
        if progress_callback is None:
            return
        try:
            maybe = progress_callback(stage, pct)
            if hasattr(maybe, "__await__"):
                await maybe
        except Exception:
            pass

    eff_user = str(user_id or "default_user").strip() or "default_user"
    prev_record = (
        artifact_store.get_artifact(existing_artifact_id, user_id=eff_user)
        if existing_artifact_id
        else None
    )
    prev_spec_dict = (
        prev_record.latest_version.spec if prev_record and prev_record.latest_version else {}
    )
    prev_manifest = (
        prev_record.latest_version.assets_manifest
        if prev_record and prev_record.latest_version
        else {}
    )

    user_asset_images: list[tuple[str, bytes]] = []
    user_files_ctx = ""
    if user_files:
        try:
            from app.media_orchestrator import extract_user_assets

            extracted = extract_user_assets(user_files)
            for item in extracted.get("images") or []:
                if isinstance(item, dict) and item.get("png_bytes"):
                    user_asset_images.append((str(item.get("label") or "asset"), item["png_bytes"]))
            user_files_ctx = str(extracted.get("text_summary") or "")
        except Exception as exc:
            _log.debug("extract_user_assets skipped: %s", exc)

    await _notify("storyboard", 10)
    if spec is None:
        if not prompt.strip():
            raise ValueError("Either prompt or spec must be provided to generate_video_artifact")
        spec = await plan_video_storyboard(
            prompt,
            style=style,
            aspect_ratio=aspect_ratio,
            language=language,
            voice=voice,
            user_files_context=user_files_ctx,
        )
    else:
        spec = spec.model_copy(deep=True)
        if style and style in (
            "educational",
            "breakdown",
            "informative",
            "story",
            "motion_graphics",
            "ad",
            "launch_video",
            "entertainment",
        ):
            spec.style = style  # type: ignore[assignment]
        if aspect_ratio in ("16:9", "9:16"):
            spec.aspect_ratio = aspect_ratio  # type: ignore[assignment]
        if language:
            spec.language = language
        if voice:
            spec.voice = voice_tts.resolve_voice(voice, language=spec.language)

    width, height = resolve_dimensions(spec.aspect_ratio, quality=quality)
    palette = VIDEO_PALETTES.get(spec.palette_theme, VIDEO_PALETTES["dark_editorial"])

    # Compute audio dirty-node diff against previous version (if editing existing artifact)
    prev_spec_obj = VideoProjectSpec(**prev_spec_dict) if prev_spec_dict.get("scenes") else None
    prev_audio_nodes = (
        {f"audio:{s.scene_id}": _audio_node_payload(s, prev_spec_obj) for s in prev_spec_obj.scenes}
        if prev_spec_obj
        else {}
    )
    next_audio_nodes = {f"audio:{s.scene_id}": _audio_node_payload(s, spec) for s in spec.scenes}
    audio_diff = artifact_store.compute_dirty_nodes(
        prev_audio_nodes, next_audio_nodes, prev_manifest
    )

    nodes_dir = _node_cache_dir()
    run_work_dir = nodes_dir / f"run_{uuid.uuid4().hex[:10]}"
    run_work_dir.mkdir(parents=True, exist_ok=True)

    new_manifest: dict[str, Any] = {}
    reused_nodes: list[str] = []
    audio_segments: list[tuple[Path, int]] = []
    timed_results: list[tuple[voice_tts.TimedSpeechResult, int]] = []

    await _notify("tts", 28)
    active_voice = spec.voice
    for sc in spec.scenes:
        a_key = f"audio:{sc.scene_id}"
        a_hash = artifact_store.compute_node_hash(next_audio_nodes[a_key])

        reused_entry = audio_diff.reusable_assets.get(a_key)
        cached_speech = (
            _reconstruct_timed_speech(reused_entry, sc, active_voice)
            if isinstance(reused_entry, dict)
            else None
        )
        if cached_speech is not None:
            reused_nodes.append(a_key)
            audio_path = Path(reused_entry["path"])
            timed_res = cached_speech
            new_manifest[a_key] = reused_entry
        else:
            cache_base = nodes_dir / f"audio_{sc.scene_id}_{a_hash}"
            timed_res = await _synthesize_scene_audio(
                sc,
                voice=active_voice,
                speech_rate=spec.speech_rate,
                cache_path=cache_base,
            )
            active_voice = timed_res.voice
            ext = ".wav" if os.getenv("KNOWLY_OFFLINE") == "1" else ".mp3"
            audio_path = cache_base.with_suffix(ext)
            new_manifest[a_key] = {
                "hash": a_hash,
                "path": str(audio_path.resolve()),
                "duration_ms": timed_res.duration_ms,
                "voice": timed_res.voice,
                "boundary_type": timed_res.boundary_type,
                "word_timings": [
                    {"text": w.text, "start_ms": w.start_ms, "end_ms": w.end_ms}
                    for w in timed_res.word_timings
                ],
            }

        audio_segments.append((audio_path, sc.pause_after_ms))
        timed_results.append((timed_res, sc.pause_after_ms))

    # Build subtitles & master narration
    merged_cues, _markers = voice_tts.build_timeline_cues(timed_results)
    srt_text = voice_tts.format_srt(merged_cues)
    ass_text = voice_tts.format_ass(
        merged_cues,
        width=width,
        height=height,
        style_preset=spec.subtitle_style if spec.subtitle_style != "none" else "clean_modern",
        highlight_words=spec.highlight_words,
    )
    srt_work_path = run_work_dir / "subtitles.srt"
    ass_work_path = run_work_dir / "subtitles.ass"
    srt_work_path.write_text(srt_text, encoding="utf-8")
    ass_work_path.write_text(ass_text, encoding="utf-8")

    master_narr_path = run_work_dir / "narration.wav"
    ffmpeg_engine.concat_audio_with_pauses(audio_segments, master_narr_path)

    # Calculate crossfade-compensated durations per scene
    base_durations = [
        max(0.6, (tr.duration_ms + max(0, int(pause_ms))) / 1000.0)
        for tr, pause_ms in timed_results
    ]
    eff_fade = (
        min(float(spec.crossfade_sec), min(base_durations) * 0.35)
        if len(spec.scenes) > 1 and spec.crossfade_sec > 0
        else 0.0
    )
    target_scene_durs = [
        base_d + (eff_fade if idx < len(base_durations) - 1 else 0.0)
        for idx, base_d in enumerate(base_durations)
    ]

    # Compute visual dirty-node diff against previous version
    prev_visual_nodes: dict[str, Any] = {}
    if prev_spec_obj:
        for _idx, s in enumerate(prev_spec_obj.scenes):
            v_key = f"visual:{s.scene_id}"
            prev_entry = prev_manifest.get(v_key) if isinstance(prev_manifest, dict) else None
            prev_dur = (
                float(prev_entry.get("target_dur_sec") or 0.0)
                if isinstance(prev_entry, dict)
                else 0.0
            )
            prev_visual_nodes[v_key] = _visual_node_payload(
                s,
                prev_spec_obj,
                target_dur_sec=prev_dur,
                width=int(prev_entry.get("width", width))
                if isinstance(prev_entry, dict)
                else width,
                height=int(prev_entry.get("height", height))
                if isinstance(prev_entry, dict)
                else height,
            )

    next_visual_nodes = {
        f"visual:{s.scene_id}": _visual_node_payload(
            s,
            spec,
            target_dur_sec=target_scene_durs[idx],
            width=width,
            height=height,
        )
        for idx, s in enumerate(spec.scenes)
    }
    visual_diff = artifact_store.compute_dirty_nodes(
        prev_visual_nodes, next_visual_nodes, prev_manifest
    )

    await _notify("scenes", 55)
    scene_clip_paths: list[Path] = []
    media_attributions: list[str] = []
    used_hashes: set[str] = set()
    used_urls: set[str] = set()
    omni_interactions: dict[str, str] = {}
    if ai_video_renderer is None and video_ai_provider.is_omni_video_available():
        ai_video_renderer = video_ai_provider.create_omni_video_renderer(omni_interactions)

    async with PlaywrightSceneRenderer() as renderer:
        for idx, sc in enumerate(spec.scenes):
            v_key = f"visual:{sc.scene_id}"
            v_hash = artifact_store.compute_node_hash(next_visual_nodes[v_key])
            reused_v = visual_diff.reusable_assets.get(v_key)
            if isinstance(reused_v, dict) and Path(str(reused_v.get("path") or "")).is_file():
                reused_nodes.append(v_key)
                clip_path = Path(reused_v["path"])
                new_manifest[v_key] = reused_v
                if reused_v.get("attribution"):
                    media_attributions.append(str(reused_v["attribution"]))
            else:
                clip_path = nodes_dir / f"visual_{sc.scene_id}_{v_hash}.mp4"
                render_info = await render_scene_clip(
                    sc,
                    clip_path,
                    work_dir=run_work_dir / sc.scene_id,
                    duration_sec=target_scene_durs[idx],
                    width=width,
                    height=height,
                    fps=spec.fps,
                    palette=palette,
                    scene_index=idx,
                    total_scenes=len(spec.scenes),
                    language=spec.language,
                    topic=spec.topic,
                    renderer=renderer,
                    used_hashes=used_hashes,
                    used_urls=used_urls,
                    user_asset_images=user_asset_images,
                    ai_video_renderer=ai_video_renderer,
                )
                if render_info.get("attribution"):
                    media_attributions.append(str(render_info["attribution"]))
                new_manifest[v_key] = {
                    "hash": v_hash,
                    "path": str(clip_path.resolve()),
                    "visual_mode": render_info["visual_mode_used"],
                    "attribution": render_info.get("attribution") or "",
                    "source_url": render_info.get("source_url") or "",
                    "target_dur_sec": round(target_scene_durs[idx], 2),
                    "width": width,
                    "height": height,
                    **(
                        {"omni_interaction_id": omni_interactions[sc.scene_id]}
                        if sc.scene_id in omni_interactions
                        else {}
                    ),
                }
            scene_clip_paths.append(clip_path)

    await _notify("assembly", 82)
    joined_video_path = run_work_dir / "joined_video.mp4"
    ffmpeg_engine.concat_video_clips(
        scene_clip_paths,
        joined_video_path,
        crossfade_sec=eff_fade,
        width=width,
        height=height,
        fps=spec.fps,
    )

    mixed_audio_path = run_work_dir / "mixed_audio.wav"
    bgm_path: Path | None = None
    if spec.bgm_mood != "none":
        bgm_path = run_work_dir / f"bgm_{spec.bgm_mood}.wav"
        video_audio_assets.generate_procedural_bgm_wav(
            bgm_path, mood=spec.bgm_mood, duration_sec=16.0
        )

    ffmpeg_engine.mix_audio_with_bgm(
        master_narr_path,
        mixed_audio_path,
        bgm_path=bgm_path,
        bgm_volume=spec.bgm_volume,
        ducking=True,
    )

    assembled_mp4 = run_work_dir / "final_video.mp4"
    ffmpeg_engine.mux_video_audio_subtitles(
        joined_video_path,
        mixed_audio_path,
        assembled_mp4,
        subtitles_ass_path=ass_work_path if spec.subtitle_style != "none" else None,
        preset="fast" if str(quality).lower() in ("fast", "720p", "preview", "draft") else "medium",
        max_size_mb=max_size_mb,
    )

    qa_report = ffmpeg_engine.validate_video_qa(
        assembled_mp4,
        expected_min_duration_ms=500,
        require_audio=True,
        expected_width=width,
        expected_height=height,
    )
    if not qa_report["passed"]:
        raise RuntimeError(f"Video QA check failed: {qa_report['issues']}")

    await _notify("saving", 94)
    final_bytes = assembled_mp4.read_bytes()
    spec_dump = spec.model_dump()
    dedup_attributions = list(dict.fromkeys(a for a in media_attributions if a))
    meta = {
        "style": spec.style,
        "aspect_ratio": spec.aspect_ratio,
        "width": width,
        "height": height,
        "duration_ms": int(qa_report["probe"]["duration_ms"]),
        "qa_report": qa_report,
        "media_attributions": dedup_attributions,
        "reused_nodes": reused_nodes,
    }

    if prev_record is not None and existing_artifact_id:
        ver_rec = artifact_store.append_version(
            artifact_id=existing_artifact_id,
            user_id=eff_user,
            edit_instruction=edit_instruction or "Video update",
            spec=spec_dump,
            assets_manifest=new_manifest,
            output_bytes=final_bytes,
            output_filename=f"video_v{prev_record.current_version + 1}.mp4",
            output_mime="video/mp4",
            metadata=meta,
            title=spec.title,
        )
        art_id = existing_artifact_id
        ver_num = ver_rec.version_num
        persisted_mp4 = ver_rec.output_file_path
    else:
        art_rec = artifact_store.create_artifact(
            user_id=eff_user,
            artifact_type="video",
            title=spec.title,
            root_prompt=prompt or spec.title,
            spec=spec_dump,
            assets_manifest=new_manifest,
            output_bytes=final_bytes,
            output_filename="video_v1.mp4",
            output_mime="video/mp4",
            metadata=meta,
        )
        art_id = art_rec.artifact_id
        ver_num = 1
        persisted_mp4 = art_rec.latest_version.output_file_path if art_rec.latest_version else ""

    persisted_srt = artifact_store.save_artifact_blob(
        art_id, ver_num, "subtitles.srt", srt_text.encode("utf-8")
    )
    persisted_ass = artifact_store.save_artifact_blob(
        art_id, ver_num, "subtitles.ass", ass_text.encode("utf-8")
    )

    shutil.rmtree(run_work_dir, ignore_errors=True)

    probe = qa_report["probe"]
    return VideoGenerationResult(
        artifact_id=art_id,
        version_num=ver_num,
        output_path=persisted_mp4,
        title=spec.title,
        style=spec.style,
        aspect_ratio=spec.aspect_ratio,
        duration_ms=int(probe["duration_ms"]),
        width=int(probe["width"]),
        height=int(probe["height"]),
        file_size_bytes=int(probe["file_size_bytes"]),
        scene_count=len(spec.scenes),
        subtitles_srt_path=persisted_srt,
        subtitles_ass_path=persisted_ass,
        spec=spec_dump,
        assets_manifest=new_manifest,
        qa_report=qa_report,
        media_attributions=dedup_attributions,
        reused_nodes=reused_nodes,
    )
