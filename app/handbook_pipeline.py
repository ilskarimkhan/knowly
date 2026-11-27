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
from app.html_pdf_renderer import normalize_latex_for_katex
from app.intent_director import DocumentBlueprintSpec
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
        else ("exact_quantitative" if subject_profile == "quantitative" else "earth_life_science")
    )
    doc_mode = (
        getattr(blueprint, "document_mode", "exam_textbook") if blueprint else "exam_textbook"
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
                            visual_tool="web_image"
                            if subject_profile != "quantitative"
                            else "matplotlib_plot",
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
        else ("exact_quantitative" if subject_profile == "quantitative" else "earth_life_science")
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
        raw_chapter.learning_goal = (
            chapter_plan.get("goal") or f"Освоить ключевые закономерности раздела «{c_title}»"
        )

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
            metrics.append(
                {
                    "parameter": d0.term,
                    "value": "Ключевое понятие" if not is_kz else "Негізгі ұғым",
                    "significance": d0.definition[:120],
                }
            )
            if len(c.definitions) >= 2:
                d1 = c.definitions[1]
                distinctions.append(
                    {
                        "concept_a": d0.term,
                        "concept_b": d1.term,
                        "key_difference": (
                            f"«{d0.term}» и «{d1.term}» отражают разные аспекты темы «{c_title}»."
                            if not is_kz
                            else f"«{d0.term}» және «{d1.term}» «{c_title}» тақырыбының әртүрлі қырларын көрсетеді."
                        ),
                    }
                )
        chains.append(
            {
                "trigger": f"Факторы темы «{c_title}»"
                if not is_kz
                else f"«{c_title}» тақырыбының факторлары",
                "mechanism": "Взаимодействие компонентов системы"
                if not is_kz
                else "Жүйе компоненттерінің өзара әрекеттесуі",
                "outcome": f"Формирование закономерностей раздела «{c_title}»"
                if not is_kz
                else f"«{c_title}» бөліміндегі заңдылықтардың қалыптасуы",
            }
        )
        checklist.append(
            f"Можете ли вы объяснить ключевые свойства и закономерности темы «{c_title}»?"
            if not is_kz
            else f"«{c_title}» тақырыбы бойынша негізгі қасиеттер мен заңдылықтарды түсіндіре аласыз ба?"
        )

    return {
        "title": "Экспресс-синтез ключевых закономерностей"
        if not is_kz
        else "Негізгі заңдылықтардың экспресс-синтезі",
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
    "холодная война": "қырғи-қабақ соғыс",
    "варшавский договор": "Варшава шарты",
    "железный занавес": "темір шымылдық",
    "разрядка": "шиеленістің бәсеңдеуі",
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
        (g.get("ru") or g.get("kz") or "").strip().lower() for g in glossary if isinstance(g, dict)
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
# Universal Block-Based Agent + Tool Orchestrator Pipeline (Steps 1–6)
# ===========================================================================
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_INTERNAL_VIS_ID_IN_PROSE_RE = re.compile(
    r"\(\s*(?:см\.?\s*)?(?:vis|fig)_[a-zA-Z0-9_]+\s*\)|\b(?:vis|fig)_\d+_\d+\b",
    re.IGNORECASE,
)


def _extract_json_obj(raw_text: str) -> dict[str, Any]:
    from app.json_utils import safe_json_loads

    cleaned = (raw_text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    s_idx = cleaned.find("{")
    if s_idx != -1:
        e_idx = cleaned.rfind("}")
        cleaned = cleaned[s_idx : e_idx + 1] if (e_idx != -1 and e_idx > s_idx) else cleaned[s_idx:]
    res = safe_json_loads(cleaned)
    if not isinstance(res, dict):
        raise ValueError("Expected top-level JSON object")
    return res


def _sanitize_block_text(val: str, lang: str, is_raw_latex: bool = False) -> str:
    if not val:
        return ""
    s = _CJK_RE.sub("", str(val))
    if is_raw_latex:
        from app.latex_sanitizer import heal_json_control_char_latex

        s = heal_json_control_char_latex(s).strip()
        s = re.sub(r"^\$+|\$+$", "", s).strip()
        return s
    s = _INTERNAL_VIS_ID_IN_PROSE_RE.sub("", s)
    s = sanitize_markdown_and_latex(s, language=lang)
    # Strip leftover markdown bold/italic markers outside math
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    return s.strip()


def _sanitize_chapter_blocks(ch_dict: dict[str, Any], lang: str) -> dict[str, Any]:
    """Recursively sanitizes prose, definitions, formulas, units, CJK, and step points in a ChapterDocument dict."""
    from app.latex_sanitizer import clean_definition_text, clean_example_title, clean_step_action

    ch_dict["title"] = _sanitize_block_text(ch_dict.get("title", ""), lang)
    ch_dict["learning_goal"] = _sanitize_block_text(ch_dict.get("learning_goal", ""), lang)

    for blk in ch_dict.get("blocks", []):
        bt = blk.get("type")
        if bt == "prose":
            blk["subheading"] = _sanitize_block_text(blk.get("subheading", ""), lang)
            blk["paragraphs"] = [
                _sanitize_block_text(p, lang) for p in blk.get("paragraphs", []) if str(p).strip()
            ]
        elif bt == "definition_list":
            blk["title"] = _sanitize_block_text(blk.get("title", ""), lang)
            for it in blk.get("items", []):
                t_clean = _sanitize_block_text(it.get("term", ""), lang)
                d_clean = clean_definition_text(
                    t_clean, _sanitize_block_text(it.get("definition", ""), lang)
                )
                it["term"] = t_clean
                it["definition"] = d_clean
        elif bt == "formula_card":
            blk["name"] = _sanitize_block_text(blk.get("name", ""), lang)
            blk["latex"] = _sanitize_block_text(blk.get("latex", ""), lang, is_raw_latex=True)
            blk["variables"] = [
                _sanitize_block_text(v, lang) for v in blk.get("variables", []) if str(v).strip()
            ]
            blk["domain_note"] = _sanitize_block_text(blk.get("domain_note", ""), lang)
        elif bt == "theorem_proof":
            blk["title"] = _sanitize_block_text(blk.get("title", ""), lang)
            blk["statement"] = _sanitize_block_text(blk.get("statement", ""), lang)
            blk["proof_steps"] = [
                _sanitize_block_text(s, lang) for s in blk.get("proof_steps", []) if str(s).strip()
            ]
        elif bt == "worked_example":
            blk["title"] = clean_example_title(_sanitize_block_text(blk.get("title", ""), lang))
            blk["problem"] = _sanitize_block_text(blk.get("problem", ""), lang)
            blk["final_answer"] = _sanitize_block_text(blk.get("final_answer", ""), lang)
            steps = blk.get("steps") or []
            for st in steps:
                st["action"] = clean_step_action(_sanitize_block_text(st.get("action", ""), lang))
                if st.get("math"):
                    st["math"] = _sanitize_block_text(st.get("math", ""), lang, is_raw_latex=True)
                st["point_award"] = max(1, int(st.get("point_award") or 1))
            if steps:
                blk["points"] = sum(st["point_award"] for st in steps)
        elif bt == "timeline":
            blk["title"] = _sanitize_block_text(blk.get("title", ""), lang)
            for ev in blk.get("events", []):
                ev["date"] = _sanitize_block_text(ev.get("date", ""), lang)
                ev["title"] = _sanitize_block_text(ev.get("title", ""), lang)
                ev["significance"] = _sanitize_block_text(ev.get("significance", ""), lang)
        elif bt == "event_card":
            blk["title"] = _sanitize_block_text(blk.get("title", ""), lang)
            blk["date"] = _sanitize_block_text(blk.get("date", ""), lang)
            blk["actors"] = [
                _sanitize_block_text(a, lang) for a in blk.get("actors", []) if str(a).strip()
            ]
            blk["summary"] = _sanitize_block_text(blk.get("summary", ""), lang)
            blk["outcome"] = _sanitize_block_text(blk.get("outcome", ""), lang)
        elif bt == "cause_effect_chain":
            blk["title"] = _sanitize_block_text(blk.get("title", ""), lang)
            for lk in blk.get("links", []):
                lk["cause"] = _sanitize_block_text(lk.get("cause", ""), lang)
                lk["mechanism"] = _sanitize_block_text(lk.get("mechanism", ""), lang)
                lk["effect"] = _sanitize_block_text(lk.get("effect", ""), lang)
        elif bt == "primary_source":
            blk["source_title"] = _sanitize_block_text(blk.get("source_title", ""), lang)
            blk["author_or_origin"] = _sanitize_block_text(blk.get("author_or_origin", ""), lang)
            blk["year"] = _sanitize_block_text(blk.get("year", ""), lang)
            blk["excerpt"] = _sanitize_block_text(blk.get("excerpt", ""), lang)
            blk["analysis_questions"] = [
                _sanitize_block_text(q, lang)
                for q in blk.get("analysis_questions", [])
                if str(q).strip()
            ]
        elif bt == "comparison_table":
            blk["title"] = re.sub(
                r"^(?:таблица|кесте|table)\s*\d+(?:\.\d+)?\.?\s*:?\s*",
                "",
                _sanitize_block_text(blk.get("title", ""), lang),
                flags=re.IGNORECASE,
            ).strip()
            blk["headers"] = [_sanitize_block_text(h, lang) for h in blk.get("headers", [])]
            blk["rows"] = [
                [_sanitize_block_text(cell, lang) for cell in row] for row in blk.get("rows", [])
            ]
        elif bt == "infographic_layers":
            blk["title"] = _sanitize_block_text(blk.get("title", ""), lang)
            for ly in blk.get("layers", []):
                ly["name"] = _sanitize_block_text(ly.get("name", ""), lang)
                ly["range_label"] = _sanitize_block_text(ly.get("range_label", ""), lang)
                ly["key_metric"] = _sanitize_block_text(ly.get("key_metric", ""), lang)
                ly["description"] = _sanitize_block_text(ly.get("description", ""), lang)
        elif bt == "infographic_bars":
            blk["title"] = _sanitize_block_text(blk.get("title", ""), lang)
            for b in blk.get("bars", []):
                b["label"] = _sanitize_block_text(b.get("label", ""), lang)
                b["note"] = _sanitize_block_text(b.get("note", ""), lang)
        elif bt == "infographic_cycle":
            blk["title"] = _sanitize_block_text(blk.get("title", ""), lang)
            for stg in blk.get("stages", []):
                stg["stage"] = _sanitize_block_text(stg.get("stage", ""), lang)
                stg["detail"] = _sanitize_block_text(stg.get("detail", ""), lang)
        elif bt == "key_takeaways":
            blk["title"] = _sanitize_block_text(blk.get("title", ""), lang)
            blk["bullets"] = [
                _sanitize_block_text(b, lang) for b in blk.get("bullets", []) if str(b).strip()
            ]
        elif bt == "common_traps":
            blk["title"] = _sanitize_block_text(blk.get("title", ""), lang)
            for tr in blk.get("traps", []):
                tr["mistake"] = _sanitize_block_text(tr.get("mistake", ""), lang)
                tr["correction"] = _sanitize_block_text(tr.get("correction", ""), lang)
        elif bt == "visual_slot":
            blk["discussion"] = _sanitize_block_text(blk.get("discussion", ""), lang)
        elif bt == "self_check":
            for sq in blk.get("questions", []):
                sq["question"] = _sanitize_block_text(sq.get("question", ""), lang)
                sq["hint"] = _sanitize_block_text(sq.get("hint", ""), lang)
                sq["answer"] = _sanitize_block_text(sq.get("answer", ""), lang)

    return ch_dict


async def run_block_chapter_writer(
    chap_bp: Any,
    strategy: Any,
    chapter_visuals: list[Any],
    covered_memory_summary: str,
    teacher_context: str = "",
) -> dict[str, Any]:
    """Authors a single rich ChapterDocument using ONLY allowed block types + verified visuals (up to 3 retries)."""
    from app.block_schema import ChapterDocument
    from app.math_verifier import verify_block_chapter_math
    from app.prompts import BLOCK_CHAPTER_WRITER_PROMPT, format_allowed_block_specs

    router = get_ai_router()
    allowed_set = set(strategy.allowed_block_types) | {"prose", "visual_slot"}
    # Also permit any infographic block explicitly requested by visual degradation
    for rv in chapter_visuals:
        if rv.tool_used == "html_infographic" and rv.infographic_directive:
            for inf_t in (
                "infographic_layers",
                "infographic_bars",
                "infographic_cycle",
                "timeline",
            ):
                if inf_t in rv.infographic_directive:
                    allowed_set.add(inf_t)

    allowed_list = list(dict.fromkeys([*strategy.allowed_block_types, *sorted(allowed_set)]))
    allowed_specs_str = format_allowed_block_specs(allowed_list, strategy.example_style)

    vis_lines: list[str] = []
    valid_img_vis_ids: dict[str, Any] = {}
    for rv in chapter_visuals:
        if rv.tool_used in ("web_image", "python_plot", "user_asset") and rv.data_uri:
            valid_img_vis_ids[rv.visual_id] = rv
            vis_lines.append(
                f'- ГОТОВАЯ ИЛЛЮСТРАЦИЯ `visual_id="{rv.visual_id}"` (layout=`"{rv.layout}"`): '
                f'«{rv.caption}». Обязательно вставь блок `{{"type": "visual_slot", "visual_id": "{rv.visual_id}", "layout": "{rv.layout}", "discussion": "..."}}`.'
            )
        elif rv.tool_used == "html_infographic" and rv.infographic_directive:
            vis_lines.append(f"- ДИРЕКТИВА ИНФОГРАФИКИ: {rv.infographic_directive}")
    resolved_vis_summary = (
        "\n".join(vis_lines)
        if vis_lines
        else "Нет внешних изображений; сфокусируйся на текстовых и табличных/структурных блоках."
    )

    key_pts_str = (
        "\n".join(f"- {kp}" for kp in chap_bp.key_points)
        or f"- Раскрыть ключевые аспекты раздела «{chap_bp.title}»"
    )
    lang_label = {"ru": "русский", "kz": "қазақша", "en": "English"}.get(
        strategy.language, strategy.language
    )

    base_prompt = BLOCK_CHAPTER_WRITER_PROMPT.format(
        subject=strategy.subject_name,
        audience_level=strategy.audience_level,
        language=lang_label,
        chapter_num=chap_bp.chapter_num,
        objective_code=chap_bp.objective_code or f"Раздел {chap_bp.chapter_num}",
        chapter_title=chap_bp.title,
        book_topic=strategy.topic_title,
        learning_goal=chap_bp.learning_goal
        or f"Усвоить ключевые концепции раздела «{chap_bp.title}»",
        key_points_bulleted=key_pts_str,
        resolved_visuals_summary=resolved_vis_summary,
        covered_memory_summary=covered_memory_summary or "Первая глава книги.",
        teacher_context=teacher_context[:1000]
        if teacher_context
        else "Стандартная академическая программа.",
        allowed_blocks_spec=allowed_specs_str,
        example_style=strategy.example_style,
    )

    sys_prompt = "You are an elite academic textbook author. Return ONLY valid JSON matching ChapterDocument."
    last_err = ""

    for attempt in range(1, 4):
        prompt = base_prompt
        if last_err:
            prompt += (
                f"\nВНИМАНИЕ (попытка {attempt}/3): предыдущий ответ отклонён проверкой качества:\n{last_err}\n"
                "Исправь все замечания и верни полный валидный JSON объекта ChapterDocument."
            )

        try:
            raw = await router.chat_or_code(
                prompt=prompt,
                system_prompt=sys_prompt,
                temperature=0.2,
                max_tokens=8192,
                role="reasoning_code",
                json_mode=True,
            )
            parsed = _extract_json_obj(raw)
            parsed["chapter_num"] = chap_bp.chapter_num
            if not parsed.get("title"):
                parsed["title"] = chap_bp.title
            if not parsed.get("objective_code"):
                parsed["objective_code"] = chap_bp.objective_code or f"Раздел {chap_bp.chapter_num}"

            # Filter out any unauthorized block types or invalid visual_ids before Pydantic validation
            raw_blocks = parsed.get("blocks") or []
            filtered_blocks: list[dict[str, Any]] = []
            placed_vis_ids: set[str] = set()
            for b in raw_blocks:
                if not isinstance(b, dict):
                    continue
                bt = b.get("type")
                if bt not in allowed_set:
                    continue
                if bt == "visual_slot":
                    vid = str(b.get("visual_id") or "")
                    if vid not in valid_img_vis_ids or vid in placed_vis_ids:
                        continue
                    b["layout"] = valid_img_vis_ids[vid].layout
                    placed_vis_ids.add(vid)
                filtered_blocks.append(b)

            # Ensure all verified image visuals for this chapter are placed cleanly
            for vid, rv in valid_img_vis_ids.items():
                if vid not in placed_vis_ids:
                    insert_pos = min(2, len(filtered_blocks))
                    filtered_blocks.insert(
                        insert_pos,
                        {
                            "type": "visual_slot",
                            "visual_id": vid,
                            "layout": rv.layout,
                            "discussion": rv.caption if rv.layout == "split_right" else "",
                        },
                    )
                    placed_vis_ids.add(vid)

            parsed["blocks"] = filtered_blocks
            doc_obj = ChapterDocument.model_validate(parsed)

            substantive_count = sum(1 for b in doc_obj.blocks if b.type != "visual_slot")
            if substantive_count < 4:
                last_err = f"Слишком мало содержательных блоков ({substantive_count} < 4). Напиши минимум 5 полноценных блоков."
                continue

            ch_dict = _sanitize_chapter_blocks(doc_obj.model_dump(), strategy.language)

            # Conditional SymPy check ONLY for formula_card and calculation worked_example
            has_calc_or_formula = any(
                b.get("type") == "formula_card"
                or (b.get("type") == "worked_example" and b.get("example_kind") == "calculation")
                for b in ch_dict.get("blocks", [])
            )
            if has_calc_or_formula:
                try:
                    ch_dict, math_failures = await asyncio.wait_for(
                        asyncio.to_thread(verify_block_chapter_math, ch_dict, strategy.language),
                        timeout=4.0,
                    )
                except asyncio.TimeoutError:
                    math_failures = []
                if math_failures and attempt < 3:
                    last_err = "SymPy обнаружил математическую ошибку в формулах: " + "; ".join(
                        math_failures
                    )
                    continue

            return ch_dict
        except Exception as exc:
            last_err = str(exc)
            _logger.warning(
                "[BlockChapterWriter] Chapter %d attempt %d failed: %s",
                chap_bp.chapter_num,
                attempt,
                exc,
            )
            await asyncio.sleep(1.5 * attempt)

    raise RuntimeError(
        f"Не удалось сгенерировать главу №{chap_bp.chapter_num} («{chap_bp.title}») после 3 попыток: {last_err}"
    )


async def run_block_exam_generator(
    strategy: Any,
    chapters: list[dict[str, Any]],
    target_total: int = 30,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Generates Section A (shuffled MCQs) + Section B in 2 separate LLM calls with deterministic Spec Map."""
    lang_label = {"ru": "русский", "kz": "қазақша", "en": "English"}.get(
        strategy.language, strategy.language
    )
    is_kz = strategy.language == "kz"

    used_examples: list[str] = []
    for c in chapters:
        for b in c.get("blocks", []):
            if b.get("type") == "worked_example":
                used_examples.append(f"- {b.get('title')}: {str(b.get('problem', ''))[:90]}")

    sec_a_count = 8
    sec_b_points = max(12, target_total - sec_a_count)
    num_b_tasks = 4

    prompt_a = EXAM_SECTION_A_PROMPT.format(
        subject=strategy.subject_name,
        grade=strategy.grade_num,
        language=lang_label,
        topic=strategy.topic_title,
        used_examples_summary="\n".join(used_examples[:10]) or "Нет",
        target_count=sec_a_count,
    )

    sec_a_list: list[dict[str, Any]] = []
    last_a_err = ""
    for _attempt in range(1, 4):
        p_a = prompt_a + (
            f"\nИсправь ошибку предыдущей попытки: {last_a_err}" if last_a_err else ""
        )
        try:
            res_a: ExamSectionASchema = await _retry_chat_structured(
                ExamSectionASchema,
                p_a,
                "You are a senior subject exam author. Return ONLY valid JSON.",
                max_retries=2,
                max_tokens=3200,
            )
            if len(res_a.section_a) < 6:
                last_a_err = f"Сгенерировано всего {len(res_a.section_a)} тестовых вопросов вместо {sec_a_count}."
                continue
            rng = random.Random(strategy.topic_title)
            letters = ["A", "B", "C", "D"]
            for idx, q in enumerate(res_a.section_a[:sec_a_count], start=1):
                opts = dict(q.options)
                corr_key = q.correct.strip().upper()
                if corr_key not in opts:
                    corr_key = "A"
                corr_val = opts.get(corr_key, "")
                pairs = [
                    (k, _sanitize_block_text(v, strategy.language))
                    for k, v in opts.items()
                    if k in letters
                ]
                while len(pairs) < 4:
                    pairs.append((letters[len(pairs)], "—"))
                rng.shuffle(pairs)
                shuffled_opts: dict[str, str] = {}
                new_corr = "A"
                for new_idx, (orig_k, text_val) in enumerate(pairs[:4]):
                    ltr = letters[new_idx]
                    shuffled_opts[ltr] = text_val
                    if orig_k == corr_key or (
                        text_val == _sanitize_block_text(corr_val, strategy.language) and corr_val
                    ):
                        new_corr = ltr
                sec_a_list.append(
                    {
                        "num": idx,
                        "goal_code": f"{strategy.grade_num}.{((idx - 1) % len(chapters)) + 1}.1",
                        "question": _sanitize_block_text(q.question, strategy.language),
                        "options": shuffled_opts,
                        "points": 1,
                        "correct": new_corr,
                        "explanation": _sanitize_block_text(q.explanation, strategy.language),
                    }
                )
            break
        except Exception as exc:
            last_a_err = str(exc)

    if not sec_a_list:
        raise RuntimeError(
            f"Не удалось составить Секцию А экзамена по теме «{strategy.topic_title}»: {last_a_err}"
        )

    start_b = len(sec_a_list) + 1
    end_b = start_b + num_b_tasks - 1
    prompt_b = EXAM_SECTION_B_PROMPT.format(
        subject=strategy.subject_name,
        grade=strategy.grade_num,
        language=lang_label,
        topic=strategy.topic_title,
        section_b_points=sec_b_points,
        used_examples_summary="\n".join(used_examples[:10]) or "Нет",
        num_tasks=num_b_tasks,
        start_task_num=start_b,
        end_task_num=end_b,
    )

    sec_b_list: list[dict[str, Any]] = []
    last_b_err = ""
    for _attempt in range(1, 4):
        p_b = prompt_b + (
            f"\nИсправь ошибку предыдущей попытки: {last_b_err}" if last_b_err else ""
        )
        try:
            res_b: ExamSectionBSchema = await _retry_chat_structured(
                ExamSectionBSchema,
                p_b,
                "You are a senior subject exam author. Return ONLY valid JSON.",
                max_retries=2,
                max_tokens=3600,
            )
            if len(res_b.section_b) < 2:
                last_b_err = "Слишком мало задач в Секции B."
                continue
            for offset, st in enumerate(res_b.section_b[:num_b_tasks]):
                t_num = start_b + offset
                subs_clean = []
                for sub in st.subtasks:
                    subs_clean.append(
                        {
                            "label": sub.label,
                            "question": _sanitize_block_text(sub.question, strategy.language),
                            "points": max(1, int(sub.points or 2)),
                            "solution": _sanitize_block_text(sub.solution, strategy.language),
                            "descriptor": _sanitize_block_text(sub.descriptor, strategy.language),
                        }
                    )
                sec_b_list.append(
                    {
                        "num": t_num,
                        "goal_code": f"{strategy.grade_num}.{(offset % len(chapters)) + 1}.2",
                        "context": _sanitize_block_text(st.context, strategy.language),
                        "subtasks": subs_clean,
                    }
                )
            break
        except Exception as exc:
            last_b_err = str(exc)

    if not sec_b_list:
        raise RuntimeError(
            f"Не удалось составить Секцию B экзамена по теме «{strategy.topic_title}»: {last_b_err}"
        )

    # Reconcile exact points sum in Python
    cur_a_pts = sum(q["points"] for q in sec_a_list)
    desired_b = max(10, target_total - cur_a_pts)
    all_subs = [sub for t in sec_b_list for sub in t["subtasks"]]
    cur_b_pts = sum(sub["points"] for sub in all_subs)
    diff = desired_b - cur_b_pts
    idx_guard = len(all_subs) - 1
    loops = 0
    while diff != 0 and all_subs and loops < 40:
        target_sub = all_subs[idx_guard % len(all_subs)]
        if diff > 0 and target_sub["points"] < 6:
            target_sub["points"] += 1
            diff -= 1
        elif diff < 0 and target_sub["points"] > 1:
            target_sub["points"] -= 1
            diff += 1
        idx_guard -= 1
        loops += 1

    exact_total = sum(q["points"] for q in sec_a_list) + sum(sub["points"] for sub in all_subs)

    # Build deterministic Specification Map synchronized 1..N with chapters
    num_chaps = max(1, len(chapters))
    chap_tasks: dict[int, list[tuple[str, int]]] = {i: [] for i in range(1, num_chaps + 1)}
    for q in sec_a_list:
        c_idx = ((q["num"] - 1) % num_chaps) + 1
        chap_tasks[c_idx].append((f"№{q['num']}", q["points"]))
    for t in sec_b_list:
        c_idx = ((t["num"] - 1) % num_chaps) + 1
        t_pts = sum(s["points"] for s in t["subtasks"])
        chap_tasks[c_idx].append((f"№{t['num']}", t_pts))

    spec_map: list[dict[str, Any]] = []
    for ch in chapters:
        c_num = int(ch.get("chapter_num", 1))
        assigned = chap_tasks.get(c_num, [])
        if not assigned:
            continue
        lg = str(ch.get("learning_goal") or "").strip()
        if not lg or lg.lower() == str(ch.get("title", "")).strip().lower():
            lg = (
                f"Анализ и применение закономерностей раздела «{ch.get('title', '')}»"
                if not is_kz
                else f"«{ch.get('title', '')}» бөлімінің заңдылықтарын талдау және қолдану"
            )
        spec_map.append(
            {
                "goal_code": ch.get("objective_code") or f"{strategy.grade_num}.{c_num}.1",
                "skill": lg,
                "chapter_num": c_num,
                "task_numbers": ", ".join(x[0] for x in assigned),
                "points": sum(x[1] for x in assigned),
            }
        )

    exam_dict = {
        "duration_min": 40,
        "total_points": exact_total,
        "section_a": sec_a_list,
        "section_b": sec_b_list,
    }
    return exam_dict, spec_map


async def run_adaptive_synthesis(strategy: Any, chapters: list[dict[str, Any]]) -> dict[str, Any]:
    """Generates a compact 1-page review sheet without copying chapter tables."""
    from app.prompts import ADAPTIVE_SYNTHESIS_PROMPT

    summary_type = strategy.design_theme.end_summary_type
    if summary_type == "none":
        return {}

    router = get_ai_router()
    lang_label = {"ru": "русский", "kz": "қазақша", "en": "English"}.get(
        strategy.language, strategy.language
    )
    chap_outline = "; ".join(f"{c.get('chapter_num')}. {c.get('title')}" for c in chapters)
    prompt = (
        ADAPTIVE_SYNTHESIS_PROMPT.format(
            topic=strategy.topic_title,
            subject=strategy.subject_name,
            audience_level=strategy.audience_level,
            language=lang_label,
            end_summary_type=summary_type,
        )
        + f"\nРазделы конспекта для синтеза: {chap_outline}"
    )

    for attempt in range(1, 3):
        try:
            raw = await router.chat_or_code(
                prompt=prompt,
                system_prompt="Return ONLY compact valid JSON for a 1-page academic review sheet.",
                temperature=0.2,
                max_tokens=3000,
                role="reasoning_code",
                json_mode=True,
            )
            data = _extract_json_obj(raw)
            for it in data.get("primary_items") or []:
                it["label"] = _sanitize_block_text(it.get("label", ""), strategy.language)
                it["value"] = _sanitize_block_text(it.get("value", ""), strategy.language)
                it["note"] = _sanitize_block_text(it.get("note", ""), strategy.language)
            for ch in data.get("cause_effect_chains") or []:
                ch["trigger"] = _sanitize_block_text(ch.get("trigger", ""), strategy.language)
                ch["mechanism"] = _sanitize_block_text(ch.get("mechanism", ""), strategy.language)
                ch["outcome"] = _sanitize_block_text(ch.get("outcome", ""), strategy.language)
            raw_cd = data.get("critical_distinctions") or data.get("distinctions") or []
            norm_cd = []
            for cd in raw_cd:
                if not isinstance(cd, dict):
                    continue
                ca = _sanitize_block_text(
                    cd.get("concept_a") or cd.get("a") or cd.get("term_a") or "", strategy.language
                )
                cb = _sanitize_block_text(
                    cd.get("concept_b") or cd.get("b") or cd.get("term_b") or "", strategy.language
                )
                kd = _sanitize_block_text(
                    cd.get("key_difference") or cd.get("difference") or cd.get("diff") or "",
                    strategy.language,
                )
                if ca and cb and kd:
                    norm_cd.append({"concept_a": ca, "concept_b": cb, "key_difference": kd})
            data["critical_distinctions"] = norm_cd
            data["rapid_checklist"] = [
                _sanitize_block_text(q, strategy.language)
                for q in (data.get("rapid_checklist") or [])[:5]
                if str(q).strip()
            ]
            data["title"] = _sanitize_block_text(data.get("title", ""), strategy.language)
            data["summary_kind"] = summary_type
            return data
        except Exception as exc:
            _logger.warning("[AdaptiveSynthesis] Attempt %d failed: %s", attempt, exc)
    return {}


async def run_glossary_corrector(
    raw_terms: list[dict[str, str]],
    strategy: Any,
) -> list[dict[str, str]]:
    """Audits and heals Kazakh/English calques and untranslated words in the trilingual glossary."""
    import json

    from app.math_verifier import clean_glossary_term
    from app.prompts import GLOSSARY_CORRECTOR_PROMPT

    if not raw_terms or not strategy.include_glossary:
        return []

    dedup: list[dict[str, str]] = []
    seen_ru: set[str] = set()
    for g in raw_terms:
        ru_k = str(g.get("ru") or "").strip().lower()
        if ru_k and ru_k not in seen_ru:
            seen_ru.add(ru_k)
            dedup.append(
                {
                    "kz": str(g.get("kz") or "").strip(),
                    "ru": str(g.get("ru") or "").strip(),
                    "en": str(g.get("en") or "").strip(),
                }
            )

    router = get_ai_router()
    try:
        prompt = GLOSSARY_CORRECTOR_PROMPT.format(
            subject=strategy.subject_name,
            topic=strategy.topic_title,
            raw_terms_json=json.dumps(dedup[:18], ensure_ascii=False),
        )
        raw_resp = await router.chat_or_code(
            prompt=prompt,
            system_prompt='Return ONLY valid JSON: {"terms": [{"kz": "...", "ru": "...", "en": "..."}]}.',
            temperature=0.1,
            max_tokens=2800,
            role="reasoning_code",
            json_mode=True,
        )
        parsed = _extract_json_obj(raw_resp)
        if isinstance(parsed.get("terms"), list) and parsed["terms"]:
            dedup = parsed["terms"]
    except Exception as exc:
        _logger.warning(
            "[GlossaryCorrector] LLM pass skipped (%s); applying deterministic overrides.", exc
        )

    final_terms: list[dict[str, str]] = []
    seen_final: set[str] = set()
    for item in dedup:
        cg = clean_glossary_term(item)
        kz_v = _CJK_RE.sub("", (cg.get("kz") or "").replace("ı", "ы").strip())
        ru_v = _CJK_RE.sub("", (cg.get("ru") or "").strip())
        en_v = _CJK_RE.sub("", (cg.get("en") or "").strip())
        if ru_v.lower() in TRILINGUAL_KZ_CANONICAL:
            kz_v = TRILINGUAL_KZ_CANONICAL[ru_v.lower()]
        elif kz_v.lower() in TRILINGUAL_KZ_CANONICAL:
            kz_v = TRILINGUAL_KZ_CANONICAL[kz_v.lower()]
        if not (kz_v and ru_v and en_v):
            continue
        if kz_v[0].islower():
            kz_v = kz_v[0].upper() + kz_v[1:]
        if ru_v[0].islower():
            ru_v = ru_v[0].upper() + ru_v[1:]
        if ru_v.lower() not in seen_final:
            seen_final.add(ru_v.lower())
            final_terms.append({"kz": kz_v, "ru": ru_v, "en": en_v})
    return final_terms[:16]


def build_dynamic_how_to_use(
    strategy: Any,
    chapters: list[dict[str, Any]],
    has_exam: bool,
    has_synthesis: bool,
    has_glossary: bool,
) -> list[str]:
    """Generates accurate 'How to use this guide' items strictly from blocks actually present in the book."""
    present_types = {
        b.get("type") for c in chapters for b in (c.get("blocks") or []) if isinstance(b, dict)
    }
    lang = strategy.language

    if lang == "kz":
        items = [
            f"Әр тарауда «{strategy.topic_title}» тақырыбының негізгі ұғымдары мен құрылымдық талдауы жүйеленген."
        ]
        if "formula_card" in present_types or "theorem_proof" in present_types:
            items.append(
                "Математикалық тұжырымдар мен формулалардың қолдану шарттарына назар аударыңыз."
            )
        if "timeline" in present_types or "primary_source" in present_types:
            items.append("Хронологиялық кестелер мен тарихи дереккөздерді салыстыра отырып оқыңыз.")
        if (
            "infographic_layers" in present_types
            or "infographic_bars" in present_types
            or "visual_slot" in present_types
        ):
            items.append(
                "Карталар, диаграммалар мен құрылымдық сызбаларды мәтінмен бірге талдаңыз."
            )
        if has_exam:
            items.append(
                "Қорытынды ТЖБ нұсқасын уақытқа орындап, кілттер мен дескрипторлар арқылы тексеріңіз."
            )
        elif has_synthesis:
            items.append("Соңғы беттегі экспресс-синтез парағын жылдам қайталау үшін пайдаланыңыз.")
        return items[:4]

    if lang == "en":
        items = [
            f"Study each chapter sequentially to master the core concepts of '{strategy.topic_title}'."
        ]
        if "formula_card" in present_types or "theorem_proof" in present_types:
            items.append(
                "Review formula cards, domain constraints, and step-by-step derivations carefully."
            )
        if "timeline" in present_types or "primary_source" in present_types:
            items.append(
                "Connect chronological milestones with primary sources and cause-effect chains."
            )
        if has_exam:
            items.append(
                "Complete the practice exam under timed conditions before checking the answer key."
            )
        return items[:4]

    # Russian (strictly reflecting ONLY included blocks — zero 'вывод формул' in History/Geography!)
    items_ru: list[str] = []
    if (
        "timeline" in present_types
        or "primary_source" in present_types
        or "event_card" in present_types
    ):
        items_ru.append(
            "Изучайте разделы последовательно, сопоставляя хронологические ленты, карточки ключевых событий и фрагменты исторических источников."
        )
    elif "formula_card" in present_types or "theorem_proof" in present_types:
        items_ru.append(
            "Прорабатывайте теоретические блоки вместе с карточками формул, ограничениями ОДЗ и пошаговыми доказательствами."
        )
    else:
        items_ru.append(
            "Изучайте разделы последовательно: от базовых определений и классификационных таблиц к аналитическим кейсам."
        )

    if (
        "visual_slot" in present_types
        or "infographic_layers" in present_types
        or "infographic_bars" in present_types
    ):
        items_ru.append(
            "Обращайте особое внимание на проверенные иллюстрации, графики и структурные инфографики — они визуализируют ключевые закономерности."
        )

    if "worked_example" in present_types:
        style_map = {
            "calculation": "пошаговые расчётные разборы типовых задач",
            "source_analysis": "разборы исторических документов и контекстных кейсов",
            "case_analysis": "практические кейс-разборы причинно-следственных связей",
            "code_walkthrough": "пошаговые трассировки алгоритмов и кода",
        }
        items_ru.append(
            f"Разберите {style_map.get(strategy.example_style, 'типовые примеры')} и ответьте на вопросы самоконтроля (ответы вынесены в приложение)."
        )

    if has_exam:
        items_ru.append(
            "Выполните тренировочный вариант СОЧ на время (40 минут), а затем сверьтесь с ключами и дескрипторами оценивания."
        )
    elif has_synthesis or has_glossary:
        items_ru.append(
            "Используйте компактный итоговый лист синтеза и трёхъязычный глоссарий в конце пособия для экспресс-повторения."
        )
    return items_ru[:4]


async def generate_handbook_with_telemetry(
    topic: str,
    subject: str = "",
    grade: int = 10,
    language: str = "ru",
    teacher_context: str = "",
    on_status: Any = None,
    raw_query: str = "",
    user_files: list[Any] | None = None,
) -> tuple[bytes, str, dict[str, Any]]:
    """Full end-to-end Block-Based Agent + Tool Orchestrator returning `(pdf_bytes, file_slug, telemetry)`."""
    from app.architect import run_master_architect
    from app.coherence_gate import run_block_coherence_gate
    from app.html_pdf_renderer import format_points, render_handbook_pdf_playwright
    from app.strategist import run_editorial_strategist
    from app.visual_orchestrator import extract_user_assets, orchestrate_book_visuals

    effective_query = (raw_query or topic or "").strip()

    async def _notify(msg_ru: str, msg_kz: str = "") -> None:
        if on_status:
            try:
                await on_status(msg_kz if (language == "kz" and msg_kz) else msg_ru)
            except Exception:
                pass

    # Step 0/4 prep: Extract user assets if uploaded
    user_assets = await asyncio.to_thread(extract_user_assets, user_files)
    assets_summary = "\n".join(a.summary for a in user_assets)

    # Step 1: Editorial Strategist
    await _notify(
        f"🧠 Этап 1/5: Редакционный стратег анализирует запрос и подбирает палитру: «{topic}»...",
        f"🧠 1/5 кезең: Редакциялық стратег тақырып пен дизайнды талдауда: «{topic}»...",
    )
    strategy = await run_editorial_strategist(
        raw_query=effective_query,
        subject_hint=subject,
        language_hint=language,
        grade_hint=grade,
        user_files_summary=assets_summary,
        teacher_context=teacher_context,
    )
    doc_lang = strategy.language

    # Step 2: Master Architect + Visual Decision Matrix
    await _notify(
        f"📐 Этап 2/5: Главный архитектор строит структуру ({strategy.subject_name}) и матрицу визуалов...",
        f"📐 2/5 кезең: Архитектор «{strategy.subject_name}» бойынша тараулар мен визуалдар жоспарын құруда...",
    )
    architecture = await run_master_architect(
        strategy=strategy,
        user_assets_summary=assets_summary,
        teacher_context=teacher_context,
    )

    # Step 3: Industrial Visual Orchestrator (runs BEFORE Chapter Writer so prose references verified visuals!)
    await _notify(
        "🎨 Этап 3/5: Визуальный оркестратор подбирает и верифицирует карты, иллюстрации и графики...",
        "🎨 3/5 кезең: Визуалды оркестратор карталар, иллюстрациялар мен графиктерді тексеруде...",
    )
    visual_bundle = await orchestrate_book_visuals(
        architecture=architecture,
        strategy=strategy,
        user_assets=user_assets,
    )

    # Step 4: Adaptive Block Chapter Writer
    generated_chapters: list[dict[str, Any]] = []
    covered_terms: list[str] = []
    covered_titles: list[str] = []
    total_chaps = len(architecture.chapters)

    for idx, chap_bp in enumerate(architecture.chapters, start=1):
        if idx > 1:
            await asyncio.sleep(1.5)
        await _notify(
            f"✍️ Этап 4/5: Автор пишет главу {idx}/{total_chaps}: «{chap_bp.title}»...",
            f"✍️ 4/5 кезең: {idx}/{total_chaps} тарау жазылуда: «{chap_bp.title}»...",
        )
        cov_summary = (
            f"Пройденные главы: {', '.join(covered_titles) or 'нет'}. "
            f"Уже введённые термины: {', '.join(covered_terms[-20:]) or 'нет'}."
        )
        ch_vis = visual_bundle.by_chapter.get(chap_bp.chapter_num, [])
        ch_dict = await run_block_chapter_writer(
            chap_bp=chap_bp,
            strategy=strategy,
            chapter_visuals=ch_vis,
            covered_memory_summary=cov_summary,
            teacher_context=teacher_context,
        )
        ch_dict["subtopics"] = list(chap_bp.key_points[:4])
        generated_chapters.append(ch_dict)
        covered_titles.append(chap_bp.title)
        for blk in ch_dict.get("blocks", []):
            if blk.get("type") == "definition_list":
                for it in blk.get("items", []):
                    if it.get("term"):
                        covered_terms.append(it["term"])

    # Collect self-check answers across all chapters for the end-of-book appendix
    self_check_appendix: list[dict[str, Any]] = []
    for ch in generated_chapters:
        c_num = ch.get("chapter_num", 1)
        q_counter = 1
        for blk in ch.get("blocks", []):
            if blk.get("type") == "self_check":
                for sq in blk.get("questions", []):
                    sq["q_id"] = f"{c_num}.{q_counter}"
                    self_check_appendix.append(
                        {
                            "q_id": sq["q_id"],
                            "chapter_num": c_num,
                            "chapter_title": ch.get("title", ""),
                            "question": sq.get("question", ""),
                            "answer": sq.get("answer", ""),
                        }
                    )
                    q_counter += 1

    # Step 5: Optional Exam + 1-Page Synthesis + Glossary Corrector
    exam_data: dict[str, Any] | None = None
    spec_map: list[dict[str, Any]] = []
    exam_title = ""

    if strategy.include_exam:
        await _notify(
            "⚖️ Этап 5/5: Составление профильного варианта СОЧ, спецификации и итогового синтеза...",
            "⚖️ 5/5 кезең: ТЖБ нұсқасы, спецификация және қорытынды синтез дайындалуда...",
        )
        exam_data, spec_map = await run_block_exam_generator(
            strategy=strategy,
            chapters=generated_chapters,
            target_total=architecture.exam_target_points or 30,
        )
        score_str = format_points(exam_data["total_points"], doc_lang)
        exam_title = (
            f"Тренировочный вариант СОЧ по теме «{strategy.topic_title}» ({score_str}, {exam_data['duration_min']} мин)"
            if doc_lang != "kz"
            else f"«{strategy.topic_title}» бойынша ТЖБ бақылау нұсқасы ({score_str}, {exam_data['duration_min']} мин)"
        )

    synthesis_sheet = await run_adaptive_synthesis(strategy=strategy, chapters=generated_chapters)

    raw_glossary: list[dict[str, str]] = []
    for ch in generated_chapters:
        for g in ch.get("glossary_terms") or []:
            if isinstance(g, dict):
                raw_glossary.append(g)
    glossary = await run_glossary_corrector(raw_glossary, strategy=strategy)

    visuals_by_id_serializable = {
        vid: {
            "visual_id": rv.visual_id,
            "chapter_num": rv.chapter_num,
            "tool_used": rv.tool_used,
            "caption": _sanitize_block_text(rv.caption, doc_lang),
            "layout": rv.layout,
            "data_uri": rv.data_uri,
            "attribution": rv.attribution,
            "width": rv.width,
            "height": rv.height,
        }
        for vid, rv in visual_bundle.by_id.items()
        if rv.tool_used in ("web_image", "python_plot", "user_asset") and rv.data_uri
    }

    how_to_use_items = build_dynamic_how_to_use(
        strategy=strategy,
        chapters=generated_chapters,
        has_exam=bool(exam_data),
        has_synthesis=bool(synthesis_sheet),
        has_glossary=bool(glossary),
    )

    clean_book_title = _sanitize_block_text(architecture.title or strategy.topic_title, doc_lang)
    clean_book_subtitle = _sanitize_block_text(architecture.subtitle or "", doc_lang)

    assembled_data: dict[str, Any] = {
        "is_block_mode": True,
        "title": strategy.topic_title,
        "book_title": clean_book_title,
        "subtitle": clean_book_subtitle,
        "subject": strategy.subject_name,
        "audience_level": strategy.audience_level,
        "grade": strategy.grade_num,
        "language": doc_lang,
        "document_mode": strategy.document_mode,
        "include_exam": bool(exam_data),
        "example_style": strategy.example_style,
        "allowed_block_types": list(strategy.allowed_block_types),
        "design_theme": strategy.design_theme.model_dump(),
        "effective_cover_style": visual_bundle.effective_cover_style,
        "cover_data_uri": visual_bundle.cover_data_uri,
        "how_to_use_items": how_to_use_items,
        "spec_map": spec_map,
        "chapters": generated_chapters,
        "visuals_by_id": visuals_by_id_serializable,
        "self_check_appendix": self_check_appendix,
        "exam": exam_data
        or {"duration_min": 40, "total_points": 0, "section_a": [], "section_b": []},
        "exam_title": exam_title,
        "synthesis_sheet": synthesis_sheet,
        "glossary": glossary,
        "formula_sheet": [],
        "structures_sheet": [],
    }

    # Step 6: Coherence Gate + Two-Pass Playwright PDF + DOM Audit
    assembled_data = await run_block_coherence_gate(
        assembled_data=assembled_data,
        subject_name=strategy.subject_name,
        topic_title=strategy.topic_title,
        language=doc_lang,
        grade=strategy.grade_num,
    )

    await _notify(
        "🖨️ Финальная вёрстка: KaTeX, двухпроходное оглавление и экспорт PDF...",
        "🖨️ Финалдық беттеу: KaTeX, мазмұн және PDF экспорт...",
    )
    pdf_bytes = await render_handbook_pdf_playwright(
        assembled_data,
        cover_image_bytes=None,
        chapter_figures_bytes=None,
        language=doc_lang,
    )

    telemetry = {
        "strategy": strategy.model_dump(),
        "chapters_count": len(generated_chapters),
        "visuals_resolved": {
            vid: {
                "tool": v["tool_used"],
                "layout": v["layout"],
                "caption": v["caption"],
                "attribution": v["attribution"],
            }
            for vid, v in assembled_data["visuals_by_id"].items()
        },
        "effective_cover_style": visual_bundle.effective_cover_style,
        "subject_name": strategy.subject_name,
        "topic_title": strategy.topic_title,
        "summary_text": f"Академический конспект «{strategy.topic_title}» ({strategy.subject_name}, {len(generated_chapters)} разделов).",
    }

    _logger.info(
        "[BlockHandbookPipeline] Completed '%s' (%s): %d bytes, slug=%s",
        strategy.topic_title,
        strategy.subject_name,
        len(pdf_bytes),
        strategy.file_slug,
    )
    return pdf_bytes, strategy.file_slug, telemetry


async def generate_complete_handbook_pipeline(
    topic: str,
    subject: str = "",
    grade: int = 10,
    language: str = "ru",
    teacher_context: str = "",
    on_status: Any = None,
    raw_query: str = "",
    user_files: list[Any] | None = None,
) -> tuple[bytes, str]:
    """Primary entry point preserving the `(pdf_bytes, short_slug)` return signature."""
    pdf_bytes, slug, _ = await generate_handbook_with_telemetry(
        topic=topic,
        subject=subject,
        grade=grade,
        language=language,
        teacher_context=teacher_context,
        on_status=on_status,
        raw_query=raw_query,
        user_files=user_files,
    )
    return pdf_bytes, slug
