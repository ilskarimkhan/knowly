"""app/handbook_pipeline.py - Multi-Stage Publishing-Grade Handbook Generation Pipeline.

Orchestrates:
1. Architect: Rigorous curriculum plan, specification map, and visual blueprint.
2. Chapter Writer: Loop generating deep chapter content (theory, examples, traps, quizzes).
3. Visual Coder: Executable Python Matplotlib generator with automated subprocess self-correction.
4. Exam & Auditor: Brand-new exam variant, arithmetic validator, and audited glossary.
5. Deterministic Validator: Verifies points sum, cleans math delimiters, and renders via Playwright.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import random
import re
import subprocess
import sys
import tempfile
from typing import Any

from app.ai_router import get_ai_router
from app.coherence_gate import audit_and_heal_handbook_coherence
from app.handbook_schema import (
    ChapterContentSchema,
    ChapterPlanItem,
    ExamAuditorSchema,
    ExamMCQItem,
    ExamSectionASchema,
    ExamSectionBSchema,
    ExamStructuredTaskItem,
    ExamSubtaskItem,
    ExamVariantData,
    HandbookPlanSchema,
    OnePageSynthesisSchema,
    PlannedVisualSpec,
    detect_subject_profile,
)
from app.html_pdf_renderer import normalize_latex_for_katex, render_handbook_pdf_playwright
from app.intent_director import (
    DocumentBlueprintSpec,
    analyze_intent_and_design,
)
from app.latex_sanitizer import sanitize_markdown_and_latex
from app.math_verifier import audit_chapter_math
from app.prompts import (
    ARCHITECT_PROMPT,
    CHAPTER_WRITER_PROMPT,
    EXAM_SECTION_A_PROMPT,
    EXAM_SECTION_B_PROMPT,
    ONE_PAGE_SYNTHESIS_PROMPT,
    VISUAL_CODER_PROMPT,
)
from app.visual_director import execute_chapter_visual
from app.visual_linter import auto_fix_matplotlib_code, lint_matplotlib_code, perform_vision_qa

_logger = logging.getLogger(__name__)


async def _retry_chat_structured(
    schema: Any,
    prompt: str,
    system_prompt: str,
    max_retries: int = 4,
    role: str = "reasoning_code",
    max_tokens: int = 6144,
) -> Any:
    """Invokes router.chat_structured with exponential backoff on 429 rate limits or timeouts."""
    router = get_ai_router()
    last_err: Exception | None = None

    for attempt in range(1, max_retries + 1):
        try:
            res = await router.chat_structured(
                schema=schema,
                prompt=prompt,
                system_prompt=system_prompt,
                role=role,
                max_tokens=max_tokens,
            )
            return res
        except Exception as e:
            last_err = e
            _logger.warning(
                "[Handbook Pipeline] Attempt %d/%d failed for %s: %s",
                attempt,
                max_retries,
                schema.__name__,
                e,
            )
            if attempt < max_retries:
                # Exponential backoff: 3s, 6s, 9s...
                await asyncio.sleep(3.0 * attempt)

    raise RuntimeError(
        f"Failed to generate structured {schema.__name__} after {max_retries} attempts: {last_err}"
    )


# ===========================================================================
# Stage 1: Architect
# ===========================================================================
async def run_architect_stage(
    topic: str,
    subject: str = "Математика",
    grade: int = 10,
    language: str = "ru",
    blueprint: DocumentBlueprintSpec | None = None,
) -> HandbookPlanSchema:
    """Stage 1: Generates strict curriculum plan and visual blueprints."""
    profile_enum = detect_subject_profile(topic=topic, subject=subject)
    subject_profile = profile_enum.value

    domain_fam = (
        getattr(blueprint, "domain_family", None)
        if blueprint
        else (
            "exact_quantitative"
            if subject_profile == "quantitative"
            else "earth_life_science"
        )
    )
    doc_mode = (
        getattr(blueprint, "document_mode", "exam_textbook")
        if blueprint
        else "exam_textbook"
    )
    tot_points = getattr(blueprint, "total_points", 30) if blueprint else 30
    section_mods_summary = (
        f"Режим: {doc_mode}. "
        f"Формулы: {getattr(blueprint.section_modules, 'include_formulas', True)}. "
        f"Стиль примеров: {getattr(blueprint.section_modules, 'example_style', 'worked_examples')}. "
        f"Итоги: {getattr(blueprint.section_modules, 'end_summary_mode', getattr(blueprint.section_modules, 'synthesis_mode', 'one_page_synthesis'))}."
        if blueprint and hasattr(blueprint, "section_modules")
        else "Стандартное учебное пособие"
    )
    short_slug_hint = getattr(blueprint, "suggested_slug", "") if blueprint else ""

    prompt = ARCHITECT_PROMPT.format(
        topic=topic,
        subject=subject,
        grade=grade,
        language="русский" if language == "ru" else "қазақша",
        domain_family=domain_fam,
        document_mode=doc_mode,
        total_points=tot_points,
        section_modules_summary=section_mods_summary,
        short_slug=short_slug_hint,
    )
    sys_prompt = "You are an elite academic curriculum architect. Return ONLY valid JSON adhering to the schema."
    plan: HandbookPlanSchema = await _retry_chat_structured(HandbookPlanSchema, prompt, sys_prompt)

    plan.subject_profile = plan.subject_profile or subject_profile
    if not plan.short_slug:
        safe_s = re.sub(r"[^\w]", "_", subject.lower())
        safe_t = re.sub(r"[^\w]", "_", topic.lower())
        plan.short_slug = f"{safe_s}_{grade}_{safe_t}".strip("_")[:45]

    # Ensure comprehensive textbook depth (minimum 5 chapters) without ANY hardcoded subject leakages!
    if len(plan.chapters) < 5:
        _logger.warning(
            "[Architect] Plan had only %d chapters. Expanding dynamically for topic '%s'.",
            len(plan.chapters),
            topic,
        )
        curr_count = len(plan.chapters)
        needed = 5 - curr_count
        is_kz = language == "kz"
        for add_i in range(1, needed + 1):
            c_idx = curr_count + add_i
            c_t = f"{topic}: Углубление {c_idx}" if not is_kz else f"{topic}: {c_idx}-бөлім"
            c_g = (
                f"Комплексный анализ закономерностей и прикладных аспектов темы «{topic}»"
                if not is_kz
                else f"«{topic}» тақырыбының негізгі заңдылықтары мен қолдану аспектілері"
            )
            plan.chapters.append(
                ChapterPlanItem(
                    chapter_num=c_idx,
                    title=c_t,
                    goal=c_g,
                    subtopics=[f"Раздел {c_idx}.1", f"Раздел {c_idx}.2"]
                    if not is_kz
                    else [f"{c_idx}.1 бөлім", f"{c_idx}.2 бөлім"],
                    required_tables=[
                        "Сводная таблица параметров и признаков"
                        if not is_kz
                        else "Параметрлер мен белгілер кестесі"
                    ],
                    planned_visuals=[
                        PlannedVisualSpec(
                            visual_id=f"fig_{c_idx}",
                            visual_tool="web_image" if subject_profile != "quantitative" else "matplotlib_plot",
                            type="image" if subject_profile != "quantitative" else "matplotlib",
                            chart_archetype="",
                            search_queries=[f"{topic} diagram", f"{topic} scheme"],
                            must_show="ключевые элементы и обозначения",
                            description=f"Иллюстрация: {c_t}",
                            caption=f"Иллюстрация: {c_t}",
                        )
                    ],
                    example_types=[
                        "Базовый пример анализа",
                        "Типовой кейс СОЧ",
                        "Практическое задание",
                    ]
                    if not is_kz
                    else [
                        "Талдау үлгісі",
                        "ТЖБ типтік тапсырмасы",
                        "Практикалық тапсырма",
                    ],
                )
            )

    return plan


# ===========================================================================
# Stage 2: Chapter Writer
# ===========================================================================
def _is_chapter_substantive(ch: ChapterContentSchema) -> bool:
    """Checks that an LLM-generated chapter is genuinely populated and not an empty/stub fallback."""
    if not ch or len(ch.theory_sections) < 2:
        return False
    total_prose = sum(len((s.explanation or "").strip()) for s in ch.theory_sections)
    if total_prose < 320:
        return False
    if len(ch.definitions) < 1 or len(ch.worked_examples) < 1:
        return False
    return True


async def run_chapter_writer_stage(
    chapter_plan: dict[str, Any],
    subject: str,
    grade: int,
    language: str,
    teacher_context: str = "",
    covered_memory_summary: str = "Отсутствует (первая глава)",
    subject_profile: str = "quantitative",
    blueprint: DocumentBlueprintSpec | None = None,
) -> ChapterContentSchema:
    """Stage 2: Generates a single comprehensive chapter with anti-duplication memory and substantive gate."""
    c_num = chapter_plan.get("chapter_num", 1)
    c_title = chapter_plan.get("title", f"Глава {c_num}")

    domain_fam = (
        getattr(blueprint, "domain_family", None)
        if blueprint
        else (
            "exact_quantitative"
            if subject_profile == "quantitative"
            else "earth_life_science"
        )
    )
    ex_style = (
        getattr(blueprint.section_modules, "example_style", "worked_examples")
        if blueprint and hasattr(blueprint, "section_modules")
        else "worked_examples"
    )

    prompt = CHAPTER_WRITER_PROMPT.format(
        subject=subject,
        grade=grade,
        chapter_num=c_num,
        chapter_title=c_title,
        language="русский" if language == "ru" else "қазақша",
        chapter_json=str(chapter_plan),
        teacher_context=teacher_context or "Отсутствует",
        covered_memory_summary=covered_memory_summary or "Отсутствует",
        domain_family=domain_fam,
        example_style=ex_style,
    )
    sys_prompt = (
        f"You are an elite textbook author in {subject}. "
        "Return a COMPLETE, deeply detailed JSON object matching ChapterContentSchema (minimum 3 rich theory_sections, definitions, and 2 worked_examples)."
    )

    raw_chapter: ChapterContentSchema | None = None
    for ch_attempt in range(1, 4):
        attempt_prompt = (
            prompt
            if ch_attempt == 1
            else (
                f"ВНИМАНИЕ: Предыдущий ответ оказался неполным или пустым! "
                f"Обязательно заполни минимум 3 подробных подраздела theory_sections (по 2-3 абзаца каждый), "
                f"3 определения definitions и 2 полных разобранных задания worked_examples!\n\n{prompt}"
            )
        )
        candidate: ChapterContentSchema = await _retry_chat_structured(
            ChapterContentSchema, attempt_prompt, sys_prompt
        )
        raw_chapter = candidate
        if _is_chapter_substantive(candidate):
            break
        _logger.warning(
            "[Chapter Writer] Chapter %d ('%s') was under-populated on attempt %d/3 — retrying...",
            c_num,
            c_title,
            ch_attempt,
        )
        await asyncio.sleep(2.0 * ch_attempt)

    assert raw_chapter is not None
    raw_chapter.chapter_num = c_num
    if not raw_chapter.title or raw_chapter.title in (
        "Раздел 1",
        "Теоретический раздел",
        "Название главы",
        f"Глава {c_num}",
    ):
        raw_chapter.title = c_title
    if (
        not raw_chapter.learning_goal
        or raw_chapter.learning_goal == "Изучение теоретического материала"
    ):
        raw_chapter.learning_goal = chapter_plan.get("goal") or f"Освоить ключевые закономерности раздела «{c_title}»"

    # Deterministic mathematical audit & curriculum normalization (SymPy identity tests, tg/ctg standard)
    if subject_profile == "quantitative":
        try:
            audited_dict = audit_chapter_math(raw_chapter.model_dump())
            return ChapterContentSchema.model_validate(audited_dict)
        except Exception as e:
            _logger.warning("[Chapter Writer] Math audit notice: %s", e)
            return raw_chapter
    return raw_chapter



# ===========================================================================
# Stage 3: Visual Coder (Python + Matplotlib with automated self-healing)
# ===========================================================================
def _execute_matplotlib_code(
    code_str: str, output_png_path: str, timeout: int = 15
) -> tuple[bool, str]:
    """Executes a standalone Matplotlib script in an isolated subprocess."""
    # Ensure script imports agg and plot style
    preamble = (
        "import matplotlib as mpl\n"
        "mpl.use('Agg')\n"
        "import matplotlib.pyplot as plt\n"
        "import numpy as np\n"
        "from app.plot_style import apply_academic_style, PALETTE\n"
        "apply_academic_style()\n"
    )

    clean_code = code_str.strip()
    if clean_code.startswith("```python"):
        clean_code = clean_code[9:]
    elif clean_code.startswith("```"):
        clean_code = clean_code[3:]
    if clean_code.endswith("```"):
        clean_code = clean_code[:-3]
    clean_code = clean_code.strip()

    # Normalize unicode subscripts/superscripts that cause SyntaxError in Python
    sub_map = str.maketrans("₀₁₂₃₄₅₆₇₈₉⁰¹²³⁴⁵⁶⁷⁸⁹", "01234567890123456789")
    clean_code = clean_code.translate(sub_map)

    # Prepend preamble if not already present
    full_script = preamble + "\n" + clean_code

    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
        f.write(full_script)
        script_file = f.name

    try:
        env = os.environ.copy()
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env["PYTHONPATH"] = repo_root + (
            os.pathsep + env["PYTHONPATH"] if "PYTHONPATH" in env else ""
        )
        env["MPLBACKEND"] = "Agg"
        res = subprocess.run(
            [sys.executable, script_file],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
        if (
            res.returncode == 0
            and os.path.exists(output_png_path)
            and os.path.getsize(output_png_path) > 1000
        ):
            return True, ""
        return False, res.stderr or res.stdout or "Script failed to produce valid PNG image"
    except Exception as e:
        return False, str(e)
    finally:
        try:
            if os.path.exists(script_file):
                os.remove(script_file)
        except Exception:
            pass


async def run_visual_coder_stage(
    visual_desc: str,
    subject: str,
    language: str,
    caption: str = "",
    max_attempts: int = 3,
) -> bytes | None:
    """Stage 3: Generates and executes a clean Matplotlib plot with AST linting and auto-fix loop."""
    router = get_ai_router()

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp_png:
        out_path = tmp_png.name

    try:
        prompt = VISUAL_CODER_PROMPT.format(
            output_path=out_path.replace("\\", "/"),
            visual_description=visual_desc,
            language="русский" if language == "ru" else "қазақша",
            subject=subject,
        )
        sys_prompt = "You are an expert Python scientific plotting developer. Return ONLY valid, executable Python code without markdown."

        last_code = ""
        last_error = ""

        for attempt in range(1, max_attempts + 1):
            if attempt == 1:
                cur_prompt = prompt
            else:
                cur_prompt = (
                    f"Previous Python script failed with stderr/linter:\n{last_error}\n\n"
                    f"Fix the code and output the corrected Python script that saves the plot to {out_path}:\n"
                    f"{last_code}"
                )

            try:
                res = await router.chat_plain(
                    prompt=cur_prompt,
                    system_prompt=sys_prompt,
                    role="reasoning_code",
                    temperature=0.1,
                )
            except Exception as e:
                _logger.warning("[Visual Coder] Attempt %d router call failed: %s", attempt, e)
                last_error = str(e)
                await asyncio.sleep(1.0)
                continue

            # Auto-fix preemptively before linting
            cleaned = auto_fix_matplotlib_code(res, language=language)
            last_code = cleaned

            # AST & Regex Linting
            is_clean, issues = lint_matplotlib_code(cleaned, language=language)
            if not is_clean and attempt < max_attempts:
                last_error = "Линтер кода выявил дефекты оформления:\n" + "\n".join(issues)
                _logger.warning("[Visual Coder] Attempt %d linting issues: %s", attempt, issues)
                await asyncio.sleep(1.0)
                continue

            success, err_msg = _execute_matplotlib_code(last_code, out_path)
            if success:
                with open(out_path, "rb") as f:
                    png_data = f.read()

                # Lightweight Vision QA if multimodal provider is configured
                try:
                    qa_ok, qa_feedback = await perform_vision_qa(
                        png_data, caption=caption or visual_desc, language=language
                    )
                    if not qa_ok and attempt < max_attempts:
                        last_error = (
                            f"Визуальный контроль (Vision QA) отклонил рисунок: {qa_feedback}"
                        )
                        _logger.warning("[Visual Coder] Vision QA rejected plot: %s", qa_feedback)
                        await asyncio.sleep(1.0)
                        continue
                except Exception:
                    pass

                return png_data

            last_error = err_msg
            _logger.warning("[Visual Coder] Attempt %d failed: %s", attempt, err_msg)
            await asyncio.sleep(1.0)

        _logger.error(
            "[Visual Coder] Failed all %d attempts for visual: %s", max_attempts, visual_desc
        )
        return None
    finally:
        try:
            if os.path.exists(out_path):
                os.remove(out_path)
        except Exception:
            pass


def _shuffle_mcq_options(item: ExamMCQItem) -> ExamMCQItem:
    """Deterministically shuffles MCQ options A, B, C, D using question text hash."""
    orig_correct_key = item.correct or "A"
    orig_correct_val = item.options.get(orig_correct_key, list(item.options.values())[0])

    opt_values = list(item.options.values())
    seed_val = int(hashlib.md5(item.question.encode("utf-8")).hexdigest()[:8], 16)
    rng = random.Random(seed_val)
    rng.shuffle(opt_values)

    letters = ["A", "B", "C", "D"]
    new_options = {}
    new_correct = "A"
    for i, val in enumerate(opt_values[:4]):
        let = letters[i]
        new_options[let] = val
        if val == orig_correct_val:
            new_correct = let

    item.options = new_options
    item.correct = new_correct
    return item


def _synthesize_high_quality_exam(
    blueprint: dict[str, Any],
    chapters: list[ChapterContentSchema],
    subject: str,
    grade: int,
    language: str,
    subject_profile: str = "quantitative",
) -> ExamAuditorSchema:
    """Deterministically builds a high-standard SOCH variant strictly derived from the chapters' concepts."""
    is_kz = language == "kz"
    target_total = int(blueprint.get("total_points", 30) or 30)
    section_a_items: list[ExamMCQItem] = []
    section_b_items: list[ExamStructuredTaskItem] = []

    num_chaps = max(1, len(chapters))
    if "section_a_count" in blueprint and int(blueprint["section_a_count"]) > 0:
        target_a_count = int(blueprint["section_a_count"])
    else:
        target_a_count = min(8, len(chapters))

    for i in range(target_a_count):
        c = chapters[i % num_chaps]
        q_num = i + 1
        goal = f"{grade}.{c.chapter_num}.1"

        if c.self_check:
            sc = c.self_check[0]
            q_text = sc.question
            corr_ans = sc.answer or (
                "Соответствует научной закономерности темы"
                if not is_kz
                else "Ғылыми заңдылыққа сәйкес келеді"
            )
            alt_opts = []
            for step_offset in (1, 2, 3):
                other_c = chapters[(i + step_offset) % num_chaps]
                if other_c.self_check:
                    alt_opts.append(other_c.self_check[0].answer)
                elif other_c.definitions:
                    alt_opts.append(other_c.definitions[0].definition)
            while len(alt_opts) < 3:
                alt_opts.append(
                    f"Относится к другим процессам темы «{c.title}»"
                    if not is_kz
                    else f"«{c.title}» тақырыбының басқа процестеріне қатысты"
                )
            all_opts = [corr_ans] + alt_opts[:3]
        elif c.definitions:
            d = c.definitions[0]
            q_text = (
                f"Какое утверждение верно раскрывает сущность понятия «{d.term}»?"
                if not is_kz
                else f"«{d.term}» ұғымының ғылыми мәніне қай тұжырым сәйкес келеді?"
            )
            corr_ans = d.definition
            alt_opts = []
            for step_offset in (1, 2, 3):
                other_c = chapters[(i + step_offset) % num_chaps]
                if other_c.definitions:
                    alt_opts.append(other_c.definitions[0].definition)
                elif other_c.self_check:
                    alt_opts.append(other_c.self_check[0].answer)
            while len(alt_opts) < 3:
                alt_opts.append(
                    f"Характеризует смежные аспекты и закономерности раздела «{c.title}»"
                    if not is_kz
                    else f"«{c.title}» бөлімінің аралас аспектілерін сипаттайды"
                )
            all_opts = [corr_ans] + alt_opts[:3]
        else:
            q_text = (
                f"Укажите правильное утверждение по теме «{c.title}»"
                if not is_kz
                else f"«{c.title}» тақырыбы бойынша дұрыс тұжырымды таңдаңыз"
            )
            corr_ans = (
                f"Отражает ключевую закономерность темы «{c.title}»"
                if not is_kz
                else f"«{c.title}» тақырыбының негізгі заңдылығын көрсетеді"
            )
            alt_opts = [
                f"Относится к разделу «{chapters[(i + 1) % num_chaps].title}»"
                if not is_kz
                else f"«{chapters[(i + 1) % num_chaps].title}» бөліміне жатады",
                f"Относится к разделу «{chapters[(i + 2) % num_chaps].title}»"
                if not is_kz
                else f"«{chapters[(i + 2) % num_chaps].title}» бөліміне жатады",
                f"Противоречит основным положениям темы «{c.title}»"
                if not is_kz
                else f"«{c.title}» негізгі ережелеріне қайшы келеді",
            ]
            all_opts = [corr_ans] + alt_opts

        item = ExamMCQItem(
            num=q_num,
            goal_code=goal,
            question=q_text,
            options={
                "A": all_opts[0],
                "B": all_opts[1] if len(all_opts) > 1 else "Вариант B",
                "C": all_opts[2] if len(all_opts) > 2 else "Вариант C",
                "D": all_opts[3] if len(all_opts) > 3 else "Вариант D",
            },
            points=1,
            correct="A",
            explanation=f"Обоснование: верный ответ — {corr_ans}"
            if not is_kz
            else f"Негіздеме: дұрыс жауап — {corr_ans}",
        )
        section_a_items.append(_shuffle_mcq_options(item))

    # Section B: Structured tasks
    task_num = len(section_a_items) + 1
    rem_points = max(target_total - len(section_a_items), 15)
    num_b_tasks = 3 if target_total <= 25 else 4
    base_p = rem_points // num_b_tasks
    p_tasks = [base_p] * (num_b_tasks - 1) + [rem_points - base_p * (num_b_tasks - 1)]

    candidate_chaps = [c for c in chapters if c.worked_examples] or chapters
    for t_idx, pts in enumerate(p_tasks):
        chap = candidate_chaps[t_idx % len(candidate_chaps)]
        goal = f"{grade}.{chap.chapter_num}.2"
        pt_a = max(1, pts // 2)
        pt_b = max(1, pts - pt_a)

        clean_context = (
            f"В рамках изучения темы «{chap.title}» анализируются ключевые факторы, процессы и закономерности."
            if not is_kz
            else f"«{chap.title}» тақырыбы бойынша негізгі факторлар, үдерістер мен заңдылықтар талданады."
        )

        terms_str = ", ".join(d.term for d in chap.definitions[:3]) or chap.title
        subtask_a = ExamSubtaskItem(
            label="a)",
            question=(
                f"Назовите и охарактеризуйте ключевые структуры, компоненты или понятия темы «{chap.title}»."
                if not is_kz
                else f"«{chap.title}» тақырыбының негізгі құрылымдары, компоненттері мен ұғымдарын атап, оларға сипаттама беріңіз."
            ),
            points=pt_a,
            solution=(
                f"Ключевые понятия: {terms_str}. Дано их научное определение и роль в системе."
                if not is_kz
                else f"Негізгі ұғымдар: {terms_str}. Олардың ғылыми анықтамасы мен рөлі берілді."
            ),
            descriptor=(
                f"Назвал ключевые элементы — 1 б.; дал научную характеристику — {pt_a - 1} б."
                if not is_kz
                else f"Негізгі элементтерді атады — 1 б.; ғылыми сипаттама берді — {pt_a - 1} б."
            ),
        )

        subtask_b = ExamSubtaskItem(
            label="b)",
            question=(
                f"Объясните причинно-следственные связи или закономерности, вытекающие из темы «{chap.title}»."
                if not is_kz
                else f"«{chap.title}» тақырыбынан туындайтын себеп-салдарлық байланыстар мен заңдылықтарды түсіндіріңіз."
            ),
            points=pt_b,
            solution=(
                f"Научно обоснован механизм протекания процесса и его практические следствия для темы «{chap.title}»."
                if not is_kz
                else f"«{chap.title}» бойынша үдерістің механизмі мен тәжірибелік салдары ғылыми негізделді."
            ),
            descriptor=(
                f"Объяснил механизм взаимосвязи — 1 б.; привел научное обоснование следствий — {pt_b - 1} б."
                if not is_kz
                else f"Өзара байланыс механизмін түсіндірді — 1 б.; салдарына ғылыми негіздеме берді — {pt_b - 1} б."
            ),
        )

        section_b_items.append(
            ExamStructuredTaskItem(
                num=task_num,
                goal_code=goal,
                context=clean_context,
                subtasks=[subtask_a, subtask_b],
            )
        )
        task_num += 1

    calc_total = len(section_a_items) + sum(
        sum(s.points for s in t.subtasks) for t in section_b_items
    )
    variant = ExamVariantData(
        duration_min=int(blueprint.get("duration_min", 40) or 40),
        total_points=calc_total,
        section_a=section_a_items,
        section_b=section_b_items,
    )

    return ExamAuditorSchema(
        exam=variant,
        corrected_formula_sheet=[],
        corrected_glossary=[],
        qa_flags=["Сформирован качественный резервный вариант СОЧ"],
    )


# Backward compatibility alias
_synthesize_deterministic_exam = _synthesize_high_quality_exam


# ===========================================================================
# Stage 4: Exam & Auditor (Split Section A + Section B Pipeline)
# ===========================================================================
async def run_exam_auditor_stage(
    blueprint: dict[str, Any],
    chapters: list[ChapterContentSchema],
    subject: str,
    grade: int,
    language: str,
    subject_profile: str = "quantitative",
    topic: str = "",
) -> ExamAuditorSchema:
    """Stage 4: Synthesizes brand-new exam split into Section A (MCQs) and Section B (Structured)."""
    used_examples = []
    for c in chapters:
        for ex in c.worked_examples:
            used_examples.append(f"Глава {c.chapter_num}: {ex.title} | {ex.problem[:100]}")

    target_total = int(
        blueprint.get("total_points", 30)
        if isinstance(blueprint, dict)
        else getattr(blueprint, "total_points", 30) or 30
    )
    section_a_target_count = min(10, max(5, target_total // 3))
    section_b_points = target_total - section_a_target_count
    start_b_task = section_a_target_count + 1
    num_b_tasks = 4
    end_b_task = start_b_task + num_b_tasks - 1

    # 1. Generate Section A (MCQs)
    prompt_a = EXAM_SECTION_A_PROMPT.format(
        topic=topic or subject,
        subject=subject,
        grade=grade,
        language="русский" if language == "ru" else "қазақша",
        target_count=section_a_target_count,
        used_examples_summary="\n".join(used_examples[:12]),
    )
    sys_prompt = "You are a senior exam auditor. Return ONLY valid JSON adhering to the schema."

    section_a_items: list[ExamMCQItem] = []
    try:
        res_a: ExamSectionASchema = await _retry_chat_structured(
            ExamSectionASchema, prompt_a, sys_prompt, max_tokens=2048, role="reasoning_code"
        )
        for item in res_a.section_a:
            section_a_items.append(_shuffle_mcq_options(item))
    except Exception as e:
        _logger.warning("[Handbook Pipeline] Stage 4 Section A generation failed: %s", e)

    # 2. Generate Section B (Structured Tasks)
    prompt_b = EXAM_SECTION_B_PROMPT.format(
        topic=topic or subject,
        subject=subject,
        grade=grade,
        language="русский" if language == "ru" else "қазақша",
        section_b_points=section_b_points,
        used_examples_summary="\n".join(used_examples[:12]),
        num_tasks=num_b_tasks,
        start_task_num=start_b_task,
        end_task_num=end_b_task,
    )

    section_b_items: list[ExamStructuredTaskItem] = []
    try:
        res_b: ExamSectionBSchema = await _retry_chat_structured(
            ExamSectionBSchema, prompt_b, sys_prompt, max_tokens=3072, role="reasoning_code"
        )
        section_b_items = res_b.section_b
    except Exception as e:
        _logger.warning("[Handbook Pipeline] Stage 4 Section B generation failed: %s", e)

    # Synthesize chapter-grounded pool for fallback or topping up under-count LLM output
    synth = _synthesize_high_quality_exam(
        blueprint=blueprint,
        chapters=chapters,
        subject=subject,
        grade=grade,
        language=language,
        subject_profile=subject_profile,
    )

    if not section_a_items:
        section_a_items = synth.exam.section_a
    elif len(section_a_items) < section_a_target_count:
        existing_qs = {q.question.strip().lower()[:40] for q in section_a_items}
        for extra_q in synth.exam.section_a:
            if len(section_a_items) >= section_a_target_count:
                break
            if extra_q.question.strip().lower()[:40] not in existing_qs:
                section_a_items.append(extra_q)
                existing_qs.add(extra_q.question.strip().lower()[:40])

    if not section_b_items:
        section_b_items = synth.exam.section_b

    # Reconcile Section B points cleanly to hit exact target_total (e.g., 30 points)
    cur_a_pts = sum(q.points for q in section_a_items)
    desired_b_pts = max(10, target_total - cur_a_pts)
    cur_b_pts = sum(sub.points for st in section_b_items for sub in st.subtasks)

    if section_b_items and cur_b_pts != desired_b_pts:
        all_subs = [sub for st in section_b_items for sub in st.subtasks]
        if all_subs:
            diff_b = desired_b_pts - cur_b_pts
            idx_s = len(all_subs) - 1
            guard = 0
            while diff_b != 0 and guard < 40:
                sub_target = all_subs[idx_s % len(all_subs)]
                if diff_b > 0 and sub_target.points < 5:
                    sub_target.points += 1
                    diff_b -= 1
                elif diff_b < 0 and sub_target.points > 1:
                    sub_target.points -= 1
                    diff_b += 1
                idx_s -= 1
                guard += 1

    calc_total = sum(q.points for q in section_a_items) + sum(
        sub.points for st in section_b_items for sub in st.subtasks
    )

    variant = ExamVariantData(
        duration_min=int(blueprint.get("duration_min", 40) or 40),
        total_points=calc_total,
        section_a=section_a_items,
        section_b=section_b_items,
    )

    return ExamAuditorSchema(
        exam=variant,
        corrected_formula_sheet=[],
        corrected_glossary=[],
        qa_flags=[],
    )


async def generate_synthesis_matrix(
    topic: str,
    subject: str,
    grade: int,
    chapters: list[ChapterContentSchema],
    language: str = "ru",
) -> dict[str, Any]:
    """Generates a high-yield 1.0-1.5 page synthesis matrix with 4 distinct cards."""
    is_kz = language == "kz"
    prompt = ONE_PAGE_SYNTHESIS_PROMPT.format(
        topic=topic,
        subject=subject,
        grade=grade,
        language="русский" if language == "ru" else "қазақша",
    )
    sys_prompt = "You are a senior academic editor. Return ONLY valid JSON adhering to the schema."
    try:
        res: OnePageSynthesisSchema = await _retry_chat_structured(
            OnePageSynthesisSchema, prompt, sys_prompt, max_tokens=2048, role="reasoning_code"
        )
        return res.model_dump()
    except Exception as e:
        _logger.warning(
            "[Handbook Pipeline] OnePageSynthesis generation failed, synthesizing deterministically: %s",
            e,
        )

    # Deterministic fallback synthesis strictly based on chapters' definitions and titles (ZERO cross-subject leaks)
    metrics = []
    distinctions = []
    chains = []
    checklist = []

    for c in chapters[:4]:
        c_title = c.title
        if c.definitions:
            d0 = c.definitions[0]
            metrics.append({
                "parameter": d0.term,
                "value": "Ключевое понятие" if not is_kz else "Негізгі ұғым",
                "significance": d0.definition[:120],
            })
            if len(c.definitions) >= 2:
                d1 = c.definitions[1]
                distinctions.append({
                    "concept_a": d0.term,
                    "concept_b": d1.term,
                    "key_difference": (
                        f"«{d0.term}» и «{d1.term}» отражают разные аспекты темы «{c_title}»."
                        if not is_kz
                        else f"«{d0.term}» және «{d1.term}» «{c_title}» тақырыбының әртүрлі қырларын көрсетеді."
                    ),
                })
        chains.append({
            "trigger": f"Факторы темы «{c_title}»" if not is_kz else f"«{c_title}» тақырыбының факторлары",
            "mechanism": "Взаимодействие компонентов системы" if not is_kz else "Жүйе компоненттерінің өзара әрекеттесуі",
            "outcome": f"Формирование закономерностей раздела «{c_title}»" if not is_kz else f"«{c_title}» бөліміндегі заңдылықтардың қалыптасуы",
        })
        checklist.append(
            f"Можете ли вы объяснить ключевые свойства и закономерности темы «{c_title}»?"
            if not is_kz
            else f"«{c_title}» тақырыбы бойынша негізгі қасиеттер мен заңдылықтарды түсіндіре аласыз ба?"
        )

    return {
        "title": "Экспресс-синтез ключевых закономерностей" if not is_kz else "Негізгі заңдылықтардың экспресс-синтезі",
        "key_metrics": metrics[:5],
        "cause_effect_chains": chains[:4],
        "critical_distinctions": distinctions[:4],
        "rapid_checklist": checklist[:5],
    }



# Canonical dictionary mapping for trilingual glossary cleanup & Russian-leak healing
TRILINGUAL_KZ_CANONICAL = {
    "дәреже": "бұрыш (градус)",
    "шаршы бұрыш": "координаталық ширек",
    "формуласı": "формуласы",
    "тождество": "тепе-теңдік",
    "бірлік шеңбер": "бірлік тригонометриялық шеңбер",
    "синусоида": "синусоида",
    "косинусоида": "косинусоида",
    "тангенсоида": "тангенсоида",
    "арксинус": "арксинус",
    "арккосинус": "арккосинус",
    "арктангенс": "арктангенс",
    "четверть": "координаталық ширек",
    "приведение": "келтіру формуласы",
    "четность": "жұптылық",
    "нечетность": "тақтылық",
    "монотонность": "монотондылық",
    "длина дуги": "доға ұзындығы",
    "единичная окружность": "бірлік шеңбер",
    "течение": "мұхит ағысы",
    "пространство": "географиялық кеңістік",
    "место": "географиялық орын",
    "орын": "географиялық орын",
    "регион": "аймақ (өңір)",
    "океан": "мұхит",
    "море": "теңіз",
    "река": "өзен",
    "дельта": "атырау (дельта)",
    "бассейн": "су алабы (бассейні)",
    "водный бассейн": "су алабы",
    "урбанизация": "урбандалу",
    "агломерация": "қалалық агломерация",
    "опустынивание": "шөлейттену",
    "климатическая зона": "климаттық белдеу",
    "климатический пояс": "климаттық белдеу",
    "осадки": "жауын-шашын",
    "воздушная масса": "ауа массасы",
    "энергетикалық теңгер": "энергетикалық теңгерім",
}


# ===========================================================================
# Stage 5: Deterministic Validator & PDF Assembly
# ===========================================================================
def validate_and_reconcile_handbook(
    plan: HandbookPlanSchema,
    chapters: list[ChapterContentSchema],
    auditor_res: ExamAuditorSchema,
    language: str = "ru",
    subject: str = "Математика",
    grade: int = 10,
    subject_profile: str = "quantitative",
) -> dict[str, Any]:
    """Stage 5: Deterministically validates scores, reconciles math delimiters, and cleans labels."""
    clean_lang = (language or "ru").lower().strip()
    is_kz = clean_lang == "kz"

    from app.math_verifier import audit_chapter_math, clean_glossary_term

    # 1. Reconcile Exam Points Arithmetics and Sequential Numbering
    exam_data = auditor_res.exam.model_dump()
    calc_total = 0

    total_a = len(exam_data.get("section_a", []))
    for idx, q in enumerate(exam_data.get("section_a", []), 1):
        q["num"] = idx
        q["question"] = sanitize_markdown_and_latex(q.get("question", ""))
        calc_total += q.get("points", 1)

    for idx, st in enumerate(exam_data.get("section_b", []), total_a + 1):
        st["num"] = idx
        st["context"] = sanitize_markdown_and_latex(st.get("context", ""))
        for sub in st.get("subtasks", []):
            sub["question"] = sanitize_markdown_and_latex(sub.get("question", ""))
            sub["solution"] = sanitize_markdown_and_latex(sub.get("solution", ""))
            sub["descriptor"] = sanitize_markdown_and_latex(sub.get("descriptor", ""))
            calc_total += sub.get("points", 1)

    # Force exact match
    exam_data["total_points"] = calc_total

    # 2. Sanitize, Normalize LaTeX and Audit Worked Examples
    clean_chapters = []
    for idx_c, c in enumerate(chapters):
        c_dict = c.model_dump()
        c_num = c_dict.get("chapter_num") or (idx_c + 1)
        c_dict["chapter_num"] = c_num
        plan_subtopics: list[str] = []
        if idx_c < len(plan.chapters):
            plan_ch = plan.chapters[idx_c]
            plan_subtopics = list(plan_ch.subtopics or [])
            if not c_dict.get("title") or c_dict.get("title") in (
                "Раздел 1",
                "Теоретический раздел",
                "Название главы",
                f"Глава {c_num}",
            ):
                c_dict["title"] = plan_ch.title
            if (
                not c_dict.get("learning_goal")
                or c_dict.get("learning_goal") == "Изучение теоретического материала"
            ):
                c_dict["learning_goal"] = plan_ch.goal

        # Populate subtopics for Cover Syllabus & TOC
        if not c_dict.get("subtopics"):
            if plan_subtopics:
                c_dict["subtopics"] = plan_subtopics
            else:
                c_dict["subtopics"] = [
                    re.sub(r"^\d+(?:\.\d+)?\s*", "", s.get("subheading", "")).strip()
                    for s in c_dict.get("theory_sections", [])
                    if s.get("subheading")
                ][:4]

        # Normalize theory explanations
        for sec in c_dict.get("theory_sections", []):
            sec["explanation"] = sanitize_markdown_and_latex(sec.get("explanation", ""))
            if sec.get("derivation"):
                sec["derivation"] = sanitize_markdown_and_latex(sec.get("derivation", ""))
        for ex in c_dict.get("worked_examples", []):
            ex["problem"] = sanitize_markdown_and_latex(ex.get("problem", ""))
            ex["final_answer"] = sanitize_markdown_and_latex(ex.get("final_answer", ""))
            for st in ex.get("steps", []):
                st["action"] = sanitize_markdown_and_latex(st.get("action", ""))
                if st.get("math"):
                    st["math"] = sanitize_markdown_and_latex(st.get("math", ""))

            # Normalize step points: each step >= 1 point, sum must equal ex.points
            steps = ex.get("steps", [])
            if not steps:
                ex["steps"] = [
                    {
                        "action": "Решение задания",
                        "math": ex.get("final_answer", ""),
                        "point_award": max(1, ex.get("points", 2)),
                    }
                ]
                steps = ex["steps"]
            for st in steps:
                if not st.get("point_award") or st.get("point_award") < 1:
                    st["point_award"] = 1
            step_sum = sum(st["point_award"] for st in steps)
            ex["points"] = max(step_sum, ex.get("points", step_sum))
            diff = ex["points"] - step_sum
            if diff > 0:
                steps[-1]["point_award"] += diff

        for q in c_dict.get("self_check", []):
            q["question"] = sanitize_markdown_and_latex(q.get("question", ""))
            q["answer"] = sanitize_markdown_and_latex(q.get("answer", ""))

        # Mathematical and notation audit (tg/ctg, quadrant tables) - only quantitative!
        if subject_profile == "quantitative":
            c_dict = audit_chapter_math(c_dict, lang=clean_lang)

        # Clean definitions tautologies & LaTeX
        for d_it in c_dict.get("definitions", []):
            d_it["term"] = sanitize_markdown_and_latex(d_it.get("term", ""), language=clean_lang)
            d_it["definition"] = sanitize_markdown_and_latex(
                d_it.get("definition", ""), language=clean_lang
            )

        c_dict["remember_box"] = [
            sanitize_markdown_and_latex(r, language=clean_lang)
            for r in c_dict.get("remember_box", [])
            if r and str(r).strip()
        ]
        for tr_it in c_dict.get("common_traps", []):
            tr_it["mistake"] = sanitize_markdown_and_latex(
                tr_it.get("mistake", ""), language=clean_lang
            )
            tr_it["correction"] = sanitize_markdown_and_latex(
                tr_it.get("correction", ""), language=clean_lang
            )

        clean_chapters.append(c_dict)

    # 3. Deterministic Specification Map (Real Cognitive Skills + Synchronized Exam Points)
    spec_rows = []
    num_chaps = max(1, len(clean_chapters))
    chap_tasks: dict[int, list[tuple[str, int]]] = {i: [] for i in range(1, num_chaps + 1)}

    plan_spec_by_chap: dict[int, tuple[str, str]] = {}
    for sp in plan.spec_map or []:
        if sp.chapter_num and sp.skill:
            plan_spec_by_chap[sp.chapter_num] = (sp.goal_code, sp.skill)

    for q in exam_data.get("section_a", []):
        q_num = q.get("num", 1)
        c_target = ((q_num - 1) % num_chaps) + 1
        chap_tasks[c_target].append((f"№{q_num}", max(1, int(q.get("points", 1)))))

    for st in exam_data.get("section_b", []):
        st_num = st.get("num", 1)
        st_pts = sum(max(1, int(sub.get("points", 1))) for sub in st.get("subtasks", []))
        c_target = ((st_num - 1) % num_chaps) + 1
        chap_tasks[c_target].append((f"№{st_num}", st_pts))

    for ch in clean_chapters:
        c_num = ch.get("chapter_num", 1)
        t_list = chap_tasks.get(c_num, [])
        if not t_list:
            continue
        t_str = ", ".join(t[0] for t in t_list)
        pts = max(1, sum(t[1] for t in t_list))

        ch_title_norm = (ch.get("title") or "").strip().lower()
        goal_code_default = f"{grade}.{c_num}.1.1"
        skill_text = ""

        if c_num in plan_spec_by_chap:
            p_code, p_skill = plan_spec_by_chap[c_num]
            if p_code:
                goal_code_default = p_code
            if p_skill.strip().lower() != ch_title_norm:
                skill_text = p_skill.strip()

        if not skill_text:
            lg = (ch.get("learning_goal") or "").strip()
            if lg and lg != "Изучение теоретического материала" and lg.lower() != ch_title_norm:
                m_code = re.match(r"^(\d+(?:\.\d+){2,3})\s+(.+)$", lg)
                if m_code:
                    goal_code_default = m_code.group(1)
                    skill_text = m_code.group(2).strip()
                else:
                    skill_text = lg
            else:
                skill_text = (
                    f"Анализ ключевых процессов и применение закономерностей раздела «{ch.get('title', '')}»"
                    if not is_kz
                    else f"«{ch.get('title', '')}» бөлімінің заңдылықтарын талдау және қолдану"
                )

        spec_rows.append(
            {
                "goal_code": goal_code_default,
                "skill": sanitize_markdown_and_latex(skill_text, language=clean_lang),
                "chapter_num": c_num,
                "task_numbers": t_str,
                "points": pts,
            }
        )

    # 4. Assemble formula sheet or structures summary and glossary
    f_sheet = list(auditor_res.corrected_formula_sheet or [])
    glossary = list(auditor_res.corrected_glossary or [])

    if len(f_sheet) < 2 and subject_profile == "quantitative":
        for c in chapters:
            c_dict = c if isinstance(c, dict) else c.model_dump()
            items = []
            for sec in c_dict.get("theory_sections", []):
                for f in sec.get("formulas", []):
                    f_name = f.get("name", "") if isinstance(f, dict) else f.name
                    f_latex = f.get("latex", "") if isinstance(f, dict) else f.latex
                    items.append({"name": f_name, "latex": f_latex})
            if items:
                ch_num = c_dict.get("chapter_num")
                ch_title = c_dict.get("title")
                sec_title = f"{ch_num}. {ch_title}"
                if not any(
                    grp.get("section") == sec_title for grp in f_sheet if isinstance(grp, dict)
                ):
                    f_sheet.append({"section": sec_title, "items": items})

    # Deduplicate formulas in each section by normalized LaTeX
    for grp in f_sheet:
        items = grp.get("items", [])
        seen_latex = set()
        deduped = []
        for it in items:
            l_key = normalize_latex_for_katex(it.get("latex", "")).replace(" ", "")
            if l_key and l_key not in seen_latex:
                seen_latex.add(l_key)
                deduped.append(it)
        grp["items"] = deduped

    # Formula sheet is strictly quantitative. For other subjects, build concise structures summary.
    structures_sheet = []
    total_formulas = sum(len(grp.get("items", [])) for grp in f_sheet)
    if subject_profile != "quantitative" or total_formulas == 0:
        f_sheet = []
        for c in chapters:
            c_dict = c if isinstance(c, dict) else c.model_dump()
            ch_num = c_dict.get("chapter_num", 1)
            ch_title = c_dict.get("title", f"Глава {ch_num}")
            tbl_found = False
            for sec in c_dict.get("theory_sections", []):
                for tbl in sec.get("tables", []):
                    # Include at most 2 summary tables to avoid bloating the handbook
                    if len(structures_sheet) < 2:
                        structures_sheet.append(
                            {
                                "section": f"{ch_num}. {tbl.get('title', ch_title)}",
                                "type": "table",
                                "headers": tbl.get("headers", []),
                                "rows": tbl.get("rows", []),
                            }
                        )
                    tbl_found = True
                    break
            if not tbl_found and c_dict.get("definitions") and len(structures_sheet) < 2:
                structures_sheet.append(
                    {
                        "section": f"{ch_num}. {ch_title} — Ключевые структуры и функции",
                        "type": "cards",
                        "items": [
                            {"name": d.get("term", ""), "description": d.get("definition", "")}
                            for d in c_dict.get("definitions", [])[:4]
                        ],
                    }
                )

    # Backfill and Clean Glossary (collect from all chapters)
    seen = {
        (g.get("ru") or g.get("kz") or "").strip().lower()
        for g in glossary
        if isinstance(g, dict)
    }
    for c in chapters:
        c_dict = c if isinstance(c, dict) else c.model_dump()
        for g in c_dict.get("glossary_terms", []):
            g_dict = g if isinstance(g, dict) else g.model_dump()
            key = (g_dict.get("ru") or g_dict.get("kz") or "").strip().lower()
            if key and key not in seen:
                seen.add(key)
                glossary.append(g_dict)

    # Clean, heal Kazakh calques/Russian leaks, and REJECT incomplete rows missing KZ/RU/EN!
    cleaned_glossary = []
    seen_gloss = set()
    for g in glossary:
        cg = clean_glossary_term(g)
        kz_val = (cg.get("kz") or "").replace("ı", "ы").strip()
        ru_val = (cg.get("ru") or "").strip()
        en_val = (cg.get("en") or "").strip()

        if kz_val.lower() in TRILINGUAL_KZ_CANONICAL:
            kz_val = TRILINGUAL_KZ_CANONICAL[kz_val.lower()]
        elif ru_val.lower() in TRILINGUAL_KZ_CANONICAL and kz_val.lower() == ru_val.lower():
            kz_val = TRILINGUAL_KZ_CANONICAL[ru_val.lower()]

        # Strictly require all three languages to be non-empty (no partial/broken rows!)
        if not (kz_val and ru_val and en_val):
            continue

        if kz_val and kz_val[0].islower():
            kz_val = kz_val[0].upper() + kz_val[1:]
        if ru_val and ru_val[0].islower():
            ru_val = ru_val[0].upper() + ru_val[1:]

        cg["kz"] = kz_val
        cg["ru"] = ru_val
        cg["en"] = en_val

        g_key = ru_val.lower()
        if g_key not in seen_gloss:
            seen_gloss.add(g_key)
            cleaned_glossary.append(cg)
    glossary = cleaned_glossary

    from app.html_pdf_renderer import format_points

    # Title cleanup: no hashtags, no duplicate subject across ALL disciplines
    title_clean = plan.title
    title_clean = re.sub(r"#\S+", "", title_clean).strip()
    title_clean = re.sub(
        r"^(?:всемирная\s+история|история\s+казахстана|математика|алгебра|геометрия|физика|биология|химия|география|история|информатика|обществознание)\s*(?:\d+\s*(?:класс|сынып)?)?\s*[:·\-–]?\s*",
        "",
        title_clean,
        flags=re.IGNORECASE,
    ).strip()

    formatted_score = format_points(calc_total, clean_lang)
    exam_title = (
        f"Тренировочный вариант СОЧ по теме «{title_clean}» ({formatted_score}, {exam_data.get('duration_min', 40)} мин)"
        if clean_lang == "ru"
        else f"«{title_clean}» бойынша ТЖБ бақылау нұсқасы ({formatted_score}, {exam_data.get('duration_min', 40)} мин)"
    )

    return {
        "title": title_clean,
        "subtitle": plan.subtitle,
        "subject": subject,
        "grade": grade,
        "language": clean_lang,
        "subject_profile": subject_profile,
        "study_tips": plan.study_tips,
        "spec_map": spec_rows,
        "chapters": clean_chapters,
        "exam": exam_data,
        "exam_title": exam_title,
        "formula_sheet": f_sheet,
        "structures_sheet": structures_sheet,
        "glossary": glossary,
    }


# ===========================================================================
# Main End-to-End Orchestrator
# ===========================================================================
async def generate_complete_handbook_pipeline(
    topic: str,
    subject: str = "Математика",
    grade: int = 10,
    language: str = "ru",
    teacher_context: str = "",
    on_status: Any = None,
) -> tuple[bytes, str]:
    """Runs the 5-stage publishing pipeline end-to-end and outputs KaTeX-rendered PDF."""
    from app.handbook_i18n import normalize_topic_title

    clean_topic = normalize_topic_title(topic, language=language)
    is_kz = language == "kz"

    # Stage 0: Intent & Design Director
    if on_status:
        try:
            msg = (
                f"🧠 Бағытты анықтау: «{clean_topic}» талдануда..."
                if is_kz
                else f"🧠 Анализ темы и дизайна: «{clean_topic}»..."
            )
            await on_status(msg)
        except Exception:
            pass

    blueprint: DocumentBlueprintSpec = await analyze_intent_and_design(
        raw_query=clean_topic,
        user_subject=subject,
        grade=grade,
        language=language,
        context_snippet=teacher_context,
    )
    effective_subject = blueprint.subject_display or subject
    effective_topic = blueprint.topic or clean_topic
    effective_profile = (
        "quantitative"
        if blueprint.domain_family in ("exact_quantitative", "mathematics", "exact_sciences")
        else (
            "natural_science"
            if blueprint.domain_family in ("earth_life_science", "natural_sciences")
            else "humanities"
        )
    )

    _logger.info(
        "[Handbook Pipeline] Starting Stage 1: Architect for '%s' (subject: %s, domain: %s, lang: %s)",
        effective_topic,
        effective_subject,
        blueprint.domain_family,
        language,
    )
    if on_status:
        try:
            msg = (
                f"📐 1/5 кезең: Архитектор оқу жоспары мен ТЖБ спецификациясын құруда: «{effective_topic}»..."
                if is_kz
                else f"📐 Этап 1/5: Архитектор формирует программу и спецификацию: «{effective_topic}»..."
            )
            await on_status(msg)
        except Exception:
            pass

    plan = await run_architect_stage(
        effective_topic,
        subject=effective_subject,
        grade=grade,
        language=language,
        blueprint=blueprint,
    )

    # Stage 2: Chapters loop with anti-duplication memory
    total_chapters = len(plan.chapters)
    _logger.info(
        "[Handbook Pipeline] Starting Stage 2: Chapter Writer for %d chapters", total_chapters
    )
    from app.visual_engine import visual_engine

    visual_engine.reset_cache()
    generated_chapters: list[ChapterContentSchema] = []
    chapter_figures_bytes: dict[int, tuple[str, bytes | None, str, str, str | None, str]] = {}
    covered_memory: dict[str, list[str]] = {"definitions": [], "formulas": []}
    used_visual_archetypes: set[str] = set()

    palette_dict = {
        "primary": blueprint.design_theme.primary_hex,
        "accent": blueprint.design_theme.accent_hex,
        "soft_bg": blueprint.design_theme.soft_bg_hex,
    }

    for idx, chap_plan in enumerate(plan.chapters, 1):
        # Rate-limit safety pause between LLM calls (prevents 429 TPM exhaustion on free tiers)
        await asyncio.sleep(2.5)
        if on_status:
            try:
                msg = (
                    f"✍️ 2/5 кезең: {idx}/{total_chapters} тарау жазылуда: «{chap_plan.title}»..."
                    if is_kz
                    else f"✍️ Этап 2/5: Пишу главу {idx}/{total_chapters}: «{chap_plan.title}»..."
                )
                await on_status(msg)
            except Exception:
                pass

        c_dict = chap_plan.model_dump()
        cov_summary = (
            f"Определения: {', '.join(covered_memory['definitions'][:15]) or 'нет'}; "
            f"Формулы: {', '.join(covered_memory['formulas'][:15]) or 'нет'}"
        )
        chapter_content = await run_chapter_writer_stage(
            c_dict,
            subject=effective_subject,
            grade=grade,
            language=language,
            teacher_context=teacher_context,
            covered_memory_summary=cov_summary,
            subject_profile=effective_profile,
            blueprint=blueprint,
        )
        generated_chapters.append(chapter_content)

        # Update covered memory
        for d in chapter_content.definitions:
            covered_memory["definitions"].append(d.term)
        for sec in chapter_content.theory_sections:
            for f in sec.formulas:
                covered_memory["formulas"].append(f.name)

        # Stage 3: Visual director for planned visual in this chapter
        if chap_plan.planned_visuals:
            vis_spec = chap_plan.planned_visuals[0]
            _logger.info(
                "[Handbook Pipeline] Executing visual: %s (tool: %s)",
                vis_spec.description,
                getattr(vis_spec, "visual_tool", ""),
            )
            if on_status:
                try:
                    tool_desc = (
                        "Векторлық инфографика"
                        if getattr(vis_spec, "visual_tool", "") == "svg_diagram"
                        else (
                            "Ғылыми иллюстрация"
                            if getattr(vis_spec, "visual_tool", "") == "web_image"
                            else "Математикалық сызба"
                        )
                    )
                    tool_desc_ru = (
                        "Векторная инфографика"
                        if getattr(vis_spec, "visual_tool", "") == "svg_diagram"
                        else (
                            "Научная иллюстрация"
                            if getattr(vis_spec, "visual_tool", "") == "web_image"
                            else "Научный график"
                        )
                    )
                    msg = (
                        f"📊 3/5 кезең: {tool_desc} дайындалуда: «{vis_spec.caption}»..."
                        if is_kz
                        else f"📊 Этап 3/5: {tool_desc_ru}: «{vis_spec.caption}»..."
                    )
                    await on_status(msg)
                except Exception:
                    pass

            cap, png_bytes, svg_text, source_label = await execute_chapter_visual(
                spec=vis_spec,
                topic=chap_plan.title,
                subject=effective_subject,
                subject_profile=effective_profile,
                language=language,
                palette=palette_dict,
                used_archetypes=used_visual_archetypes,
                chapter_content=chapter_content,
            )
            # Clean Omit: only insert visual if verified content exists
            if png_bytes is not None or (svg_text and len(svg_text) > 20):
                layout_type = getattr(vis_spec, "layout_type", "wide") or "wide"
                anchor = getattr(vis_spec, "anchor_subtopic", "") or ""
                chapter_figures_bytes[chap_plan.chapter_num] = (
                    cap or vis_spec.caption,
                    png_bytes,
                    layout_type,
                    anchor,
                    svg_text,
                    source_label,
                )

    # Cover Overview Visual (generate distinct overview strictly from real figures of this run; NO math/cube fallback!)
    cover_png_bytes: bytes | None = None
    try:
        from app.academic_plotter import compose_cover_grid_from_chapter_figures

        figures_list = [
            (item[0], item[1])
            for item in chapter_figures_bytes.values()
            if item[1] is not None
        ]
        if len(figures_list) >= 2:
            cover_png_bytes = compose_cover_grid_from_chapter_figures(
                figures_list, subject=effective_subject, topic=effective_topic, lang=language
            )
    except Exception as e:
        _logger.warning("Cover visual generation skipped: %s", e)

    # High-Yield 1-Page Synthesis Matrix
    synthesis_matrix: dict[str, Any] = {}
    try:
        synthesis_matrix = await generate_synthesis_matrix(
            topic=effective_topic,
            subject=effective_subject,
            grade=grade,
            chapters=generated_chapters,
            language=language,
        )
    except Exception as e:
        _logger.warning("Synthesis matrix generation notice: %s", e)

    # Stage 4: Exam & Auditor
    await asyncio.sleep(1.5)
    _logger.info("[Handbook Pipeline] Starting Stage 4: Exam & Auditor")
    if on_status:
        try:
            msg = (
                "⚖️ 4/5 кезең: Жаңа ТЖБ емтихан нұсқасы, дескрипторлар және сөздік жасалуда..."
                if is_kz
                else "⚖️ Этап 4/5: Составление варианта СОЧ, дескрипторов и академического глоссария..."
            )
            await on_status(msg)
        except Exception:
            pass

    auditor_res = await run_exam_auditor_stage(
        plan.exam_blueprint.model_dump(),
        generated_chapters,
        subject=effective_subject,
        grade=grade,
        language=language,
        subject_profile=effective_profile,
        topic=effective_topic,
    )

    # Stage 5: Deterministic Validator
    _logger.info("[Handbook Pipeline] Starting Stage 5: Validation & PDF Assembly")
    if on_status:
        try:
            msg = (
                "🖨️ 5/5 кезең: Балдарды тексеру, KaTeX типографикасы және Playwright PDF экспорт..."
                if is_kz
                else "🖨️ Этап 5/5: Сверка баллов, верстка KaTeX и генерация PDF через Playwright..."
            )
            await on_status(msg)
        except Exception:
            pass

    assembled_data = validate_and_reconcile_handbook(
        plan,
        generated_chapters,
        auditor_res,
        language=language,
        subject=effective_subject,
        grade=grade,
        subject_profile=effective_profile,
    )

    # Attach dynamic theme and synthesis matrix
    assembled_data["design_theme"] = blueprint.design_theme.model_dump()
    assembled_data["section_modules"] = blueprint.section_modules.model_dump()
    assembled_data["how_to_use_items"] = blueprint.how_to_use_items
    assembled_data["synthesis_matrix"] = synthesis_matrix
    assembled_data["subject"] = effective_subject
    assembled_data["title"] = effective_topic
    assembled_data["document_mode"] = getattr(blueprint, "document_mode", "exam_textbook")
    assembled_data["domain_family"] = getattr(blueprint, "domain_family", "exact_quantitative")

    # Coherence Gate: audit assembled data for any cross-subject contaminants
    assembled_data = await audit_and_heal_handbook_coherence(
        assembled_data, blueprint=blueprint, language=language
    )

    # Render via Playwright + KaTeX
    pdf_bytes = await render_handbook_pdf_playwright(
        assembled_data,
        cover_image_bytes=cover_png_bytes,
        chapter_figures_bytes=chapter_figures_bytes,
        language=language,
    )

    _logger.info(
        "[Handbook Pipeline] Successfully generated PDF (%d bytes, slug: %s)",
        len(pdf_bytes),
        plan.short_slug,
    )
    return pdf_bytes, plan.short_slug
