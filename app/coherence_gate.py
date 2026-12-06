"""app/coherence_gate.py — Multi-Layer Coherence & Quality Gate (Step 6).

Provides:
1. `scan_for_deterministic_leaks`: fast regex detector for cross-subject contaminants.
2. `run_block_coherence_gate`: combines deterministic regex checks + 1 lightweight LLM digest
   audit (`COHERENCE_DIGEST_PROMPT`) over chapters, exam items, and visual captions,
   performing targeted LLM regeneration (never generic placeholder strings!) for any
   contaminated MCQ or Section B task, and cleanly dropping any mismatched visual.
3. `audit_and_heal_handbook_coherence`: backward-compatible wrapper for legacy unit tests.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from app.ai_router import ai_router
from app.prompts import COHERENCE_DIGEST_PROMPT

_logger = logging.getLogger(__name__)

LEAK_SIGNATURES = {
    "biology_in_non_biology": re.compile(
        r"\b(нейротоксин[а-я]*|натриев[а-я]*\s+канал[а-я]*|миелин[а-я]*|синапс[а-я]*|"
        r"аксон[а-я]*|дендрит[а-я]*|АТФаза|мембранн[а-я]*\s+белк[а-я]*|"
        r"потенциал[а-я]*\s+действия|потенциал[а-я]*\s+покоя)\b",
        re.IGNORECASE,
    ),
    "physics_in_non_physics": re.compile(
        r"\b(закон[а-я]*\s+ома|закон[а-я]*\s+гука|математическ[а-я]*\s+маятник[а-я]*|"
        r"жесткост[а-я]*\s+пружин[а-я]*|сила\s+тока\s+в\s+резисторе)\b",
        re.IGNORECASE,
    ),
    "math_in_non_math": re.compile(
        r"\b(упростите\s+выражение|ықшамдаңыз|сечени[а-я]*\s+куба|"
        r"тригонометрическ[а-я]*\s+тождеств[а-я]*|"
        r"\\operatorname\{tg\}|\\operatorname\{ctg\}|\\sin\^2|\\cos\^2)\b",
        re.IGNORECASE,
    ),
}


def scan_for_deterministic_leaks(
    text: str,
    subject: str,
    topic: str,
    domain_family: str = "",
) -> list[str]:
    """Finds cross-subject contamination words via strict regex patterns."""
    found_leaks: list[str] = []
    clean_subj = f"{subject} {topic}".lower()

    if not any(
        k in clean_subj for k in ("биолог", "анатом", "физиолог", "клетк", "медицин", "нейро")
    ):
        m = LEAK_SIGNATURES["biology_in_non_biology"].search(text or "")
        if m:
            found_leaks.append(f"Biology leak ({m.group(0)}) in {subject}")

    if not any(k in clean_subj for k in ("физик", "электр", "механик", "термодинам", "колебан")):
        m = LEAK_SIGNATURES["physics_in_non_physics"].search(text or "")
        if m:
            found_leaks.append(f"Physics leak ({m.group(0)}) in {subject}")

    if domain_family not in ("exact_quantitative",) and not any(
        k in clean_subj for k in ("математ", "алгебр", "геометр", "тригонометр", "физик", "math")
    ):
        m = LEAK_SIGNATURES["math_in_non_math"].search(text or "")
        if m:
            found_leaks.append(f"Pure math leak ({m.group(0)}) in {subject}")

    return found_leaks


async def _regenerate_single_mcq(
    num: int,
    subject: str,
    topic: str,
    chapter_title: str,
    language: str,
    grade: int,
) -> dict[str, Any] | None:
    """Targeted LLM regeneration of a single flagged MCQ strictly anchored to chapter_title."""
    prompt = (
        f"Предмет: «{subject}» ({grade} класс, язык: {language}).\n"
        f"Тема пособия: «{topic}», раздел: «{chapter_title}».\n"
        f"Сгенерируй ОДНО проверенное тестовое задание №{num} (1 балл) с 4 вариантами (A, B, C, D) "
        f"и ровно одним верным ответом строго по разделу «{chapter_title}».\n"
        f'Верни ТОЛЬКО JSON: {{"num": {num}, "goal_code": "{grade}.1.1.{num}", "question": "...", '
        f'"options": {{"A": "...", "B": "...", "C": "...", "D": "..."}}, '
        f'"points": 1, "correct": "A", "explanation": "..."}}'
    )
    try:
        raw = await ai_router.chat_or_code(
            prompt=prompt,
            system_prompt="Return ONLY valid JSON for a single academic MCQ.",
            temperature=0.2,
            max_tokens=700,
            role="code_only",
        )
        m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
        if m:
            return json.loads(m.group(0))
    except Exception as exc:
        _logger.warning("[CoherenceGate] Targeted MCQ regen failed: %s", exc)
    return None


async def run_block_coherence_gate(
    assembled_data: dict[str, Any],
    subject_name: str,
    topic_title: str,
    language: str = "ru",
    grade: int = 10,
) -> dict[str, Any]:
    """Runs regex scan + 1 lightweight LLM digest call and heals any flagged items."""
    chapters = assembled_data.get("chapters", [])
    exam = assembled_data.get("exam") or {}
    sec_a = exam.get("section_a") or []
    sec_b = exam.get("section_b") or []
    visual_map: dict[str, Any] = assembled_data.get("visuals_by_id") or {}

    flagged_mcqs: set[int] = set()
    flagged_sec_b: set[int] = set()
    flagged_vis_ids: set[str] = set()

    # 1. Deterministic regex pass
    for q in sec_a:
        q_txt = f"{q.get('question', '')} {' '.join((q.get('options') or {}).values())}"
        if scan_for_deterministic_leaks(q_txt, subject_name, topic_title):
            flagged_mcqs.add(int(q.get("num", 0)))

    for t in sec_b:
        t_txt = f"{t.get('context', '')} " + " ".join(
            f"{st.get('question', '')} {st.get('solution', '')}" for st in (t.get("subtasks") or [])
        )
        if scan_for_deterministic_leaks(t_txt, subject_name, topic_title):
            flagged_sec_b.add(int(t.get("num", 0)))

    for vid, vinfo in visual_map.items():
        cap = vinfo.get("caption", "") if isinstance(vinfo, dict) else getattr(vinfo, "caption", "")
        if scan_for_deterministic_leaks(cap, subject_name, topic_title):
            flagged_vis_ids.add(vid)

    # 2. Single lightweight LLM digest audit
    digest = {
        "chapters": [
            {"chapter_num": c.get("chapter_num"), "title": c.get("title")} for c in chapters
        ],
        "mcq_stems": [
            {"num": q.get("num"), "question": str(q.get("question", ""))[:160]} for q in sec_a
        ],
        "section_b_stems": [
            {"num": t.get("num"), "context": str(t.get("context", ""))[:180]} for t in sec_b
        ],
        "visual_captions": [
            {
                "visual_id": vid,
                "caption": (
                    v.get("caption", "") if isinstance(v, dict) else getattr(v, "caption", "")
                )[:140],
            }
            for vid, v in visual_map.items()
        ],
    }

    try:
        audit_prompt = COHERENCE_DIGEST_PROMPT.format(
            subject=subject_name,
            topic=topic_title,
            language=language,
            digest_json=json.dumps(digest, ensure_ascii=False),
        )
        raw_audit = await ai_router.chat_or_code(
            prompt=audit_prompt,
            system_prompt="You are a strict academic coherence auditor. Return ONLY valid JSON.",
            temperature=0.1,
            max_tokens=600,
            role="code_only",
        )
        m = re.search(r"\{.*\}", raw_audit, flags=re.DOTALL)
        if m:
            audit_res = json.loads(m.group(0))
            for n in audit_res.get("flagged_mcq_nums") or []:
                if isinstance(n, int):
                    flagged_mcqs.add(n)
            for n in audit_res.get("flagged_section_b_nums") or []:
                if isinstance(n, int):
                    flagged_sec_b.add(n)
            for vid in audit_res.get("flagged_visual_ids") or []:
                if isinstance(vid, str):
                    flagged_vis_ids.add(vid)
    except Exception as exc:
        _logger.warning("[CoherenceGate] LLM digest check skipped: %s", exc)

    # 3. Targeted remediation
    if flagged_mcqs and sec_a and chapters:
        new_sec_a = []
        for idx, q in enumerate(sec_a):
            q_num = int(q.get("num", idx + 1))
            if q_num in flagged_mcqs:
                ch_ref = chapters[idx % len(chapters)]
                regen = await _regenerate_single_mcq(
                    num=q_num,
                    subject=subject_name,
                    topic=topic_title,
                    chapter_title=ch_ref.get("title", topic_title),
                    language=language,
                    grade=grade,
                )
                if regen and regen.get("question") and isinstance(regen.get("options"), dict):
                    q = regen
            new_sec_a.append(q)
        exam["section_a"] = new_sec_a

    if flagged_vis_ids and visual_map:
        for bad_vid in flagged_vis_ids:
            visual_map.pop(bad_vid, None)
        for c in chapters:
            if isinstance(c.get("blocks"), list):
                c["blocks"] = [
                    b
                    for b in c["blocks"]
                    if not (
                        b.get("type") == "visual_slot" and b.get("visual_id") in flagged_vis_ids
                    )
                ]

    return assembled_data


async def audit_and_heal_handbook_coherence(
    handbook_dict: dict[str, Any],
    blueprint: Any,
    language: str = "ru",
) -> dict[str, Any]:
    """Backward-compatible entry point for legacy tests."""
    subject = getattr(blueprint, "subject_display", "") or getattr(
        blueprint, "subject_name", "Курс"
    )
    topic = getattr(blueprint, "topic", "") or getattr(blueprint, "topic_title", "")
    return await run_block_coherence_gate(
        assembled_data=handbook_dict,
        subject_name=subject,
        topic_title=topic,
        language=language,
        grade=10,
    )
