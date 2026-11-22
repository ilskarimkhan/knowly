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
import logging
import os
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
    ExamStructuredTaskItem,
    ExamSubtaskItem,
    ExamVariantData,
    HandbookPlanSchema,
    PlannedVisualSpec,
)
from app.html_pdf_renderer import normalize_latex_for_katex, render_handbook_pdf_playwright
from app.prompts import (
    ARCHITECT_PROMPT,
    CHAPTER_WRITER_PROMPT,
    EXAM_AUDITOR_PROMPT,
    VISUAL_CODER_PROMPT,
)

_logger = logging.getLogger(__name__)


async def _retry_chat_structured(
    schema: Any,
    prompt: str,
    system_prompt: str,
    max_retries: int = 3,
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
                # Exponential backoff: 2s, 4s...
                await asyncio.sleep(2.0 * attempt)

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
) -> HandbookPlanSchema:
    """Stage 1: Generates strict curriculum plan and visual blueprints."""
    prompt = ARCHITECT_PROMPT.format(
        topic=topic,
        subject=subject,
        grade=grade,
        language="русский" if language == "ru" else "қазақша",
    )
    sys_prompt = "You are an elite academic curriculum architect. Return ONLY valid JSON adhering to the schema."
    plan: HandbookPlanSchema = await _retry_chat_structured(HandbookPlanSchema, prompt, sys_prompt)

    # Ensure comprehensive textbook depth (minimum 6 chapters for major high-school syllabi)
    if len(plan.chapters) < 5:
        _logger.warning(
            "[Architect] Plan had only %d chapters. Expanding to full academic curriculum.",
            len(plan.chapters),
        )
        is_kz = language == "kz"
        clean_t = topic.lower()
        if "тригонометр" in clean_t:
            canonical_titles_ru = [
                (
                    "Радианная мера угла и единичная тригонометрическая окружность",
                    "Связь радиан и градусов, определение углов на окружности",
                ),
                (
                    "Определения тригонометрических функций (sin, cos, tg, ctg) и табличные значения",
                    "Значения функций основных углов, знаки по четвертям",
                ),
                (
                    "Основные тригонометрические тождества и методы доказательства",
                    "Тождества первой и второй групп, упрощение выражений",
                ),
                ("Формулы приведения", "Мнемоническое правило для формул вида pi/2 +- a, pi +- a"),
                (
                    "Формулы сложения, двойного и половинного угла",
                    "Вывод формул и применение к вычислению нестандартных углов",
                ),
                (
                    "Преобразование суммы и разности функций в произведение и обратно",
                    "Методы разложения на множители тригонометрических выражений",
                ),
            ]
            canonical_titles_kz = [
                (
                    "Бұрыштың радиандық өлшемі және бірлік тригонометриялық дөңгелек",
                    "Радиан мен градус байланысы, дөңгелек бойындағы бұрыштар",
                ),
                (
                    "Тригонометриялық функциялардың анықтамасы және ширектердегі таңбалары",
                    "Негізгі бұрыштардың мәндері, координаталық ширектер",
                ),
                (
                    "Негізгі тригонометриялық теңбе-теңдіктер және дәлелдеу әдістері",
                    "Негізгі теңбе-теңдіктер, өрнектерді ықшамдау",
                ),
                ("Келтіру формулалары", "Функция атауы мен таңбасын анықтау ережесі"),
                (
                    "Қосу формулалары, қос және жарты бұрыш формулалары",
                    "Формулаларды қорыту және стандартты емес бұрыштарды есептеу",
                ),
                (
                    "Тригонометриялық функциялардың қосындысы мен айырымын көбейтіндіге түрлендіру",
                    "Өрнектерді көбейткіштерге жіктеу әдістері",
                ),
            ]
            source_titles = canonical_titles_kz if is_kz else canonical_titles_ru
            new_chapters = []
            for c_idx, (c_t, c_g) in enumerate(source_titles, 1):
                new_chapters.append(
                    ChapterPlanItem(
                        chapter_num=c_idx,
                        title=c_t,
                        goal=c_g,
                        subtopics=[f"Раздел {c_idx}.1", f"Раздел {c_idx}.2"],
                        required_tables=["Справочная таблица значений"],
                        planned_visuals=[
                            PlannedVisualSpec(
                                visual_id=f"fig_{c_idx}",
                                type="matplotlib",
                                description=f"График по теме {c_t}",
                                caption=f"Иллюстрация к главе {c_idx}: {c_t}",
                            )
                        ],
                        example_types=[
                            "Базовый пример",
                            "Типовая задача СОЧ",
                            "Комбинированная задача",
                        ],
                    )
                )
            plan.chapters = new_chapters

    return plan


# ===========================================================================
# Stage 2: Chapter Writer
# ===========================================================================
async def run_chapter_writer_stage(
    chapter_plan: dict[str, Any],
    subject: str,
    grade: int,
    language: str,
    teacher_context: str = "",
) -> ChapterContentSchema:
    """Stage 2: Generates a single comprehensive chapter."""
    c_num = chapter_plan.get("chapter_num", 1)
    c_title = chapter_plan.get("title", f"Глава {c_num}")

    prompt = CHAPTER_WRITER_PROMPT.format(
        subject=subject,
        grade=grade,
        chapter_num=c_num,
        chapter_title=c_title,
        language="русский" if language == "ru" else "қазақша",
        chapter_json=str(chapter_plan),
        teacher_context=teacher_context or "Отсутствует",
    )
    sys_prompt = f"You are a master teacher in {subject}. Write deeply rigorous, textbook-quality content in JSON."
    return await _retry_chat_structured(ChapterContentSchema, prompt, sys_prompt)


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
    max_attempts: int = 3,
) -> bytes | None:
    """Stage 3: Generates and executes a clean Matplotlib plot with auto-fix loop."""
    router = get_ai_router()

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp_png:
        out_path = tmp_png.name

    try:
        prompt = VISUAL_CODER_PROMPT.format(
            output_path=out_path.replace("\\", "/"),
            visual_description=visual_desc,
            language="русский" if language == "ru" else "қазақша",
        )
        sys_prompt = "You are an expert Python scientific plotting developer. Return ONLY valid, executable Python code without markdown."

        last_code = ""
        last_error = ""

        for attempt in range(1, max_attempts + 1):
            if attempt == 1:
                cur_prompt = prompt
            else:
                cur_prompt = (
                    f"Previous Python script failed with stderr:\n{last_error}\n\n"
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
            # Strip markdown fences if LLM wrapped code
            cleaned = res.strip()
            if cleaned.startswith("```"):
                lines = cleaned.splitlines()
                if lines and lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].startswith("```"):
                    lines = lines[:-1]
                cleaned = "\n".join(lines).strip()
            last_code = cleaned

            success, err_msg = _execute_matplotlib_code(last_code, out_path)
            if success:
                with open(out_path, "rb") as f:
                    return f.read()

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


def _synthesize_deterministic_exam(
    blueprint: dict[str, Any],
    chapters: list[ChapterContentSchema],
    subject: str,
    grade: int,
    language: str,
) -> ExamAuditorSchema:
    """Deterministically builds a valid ExamAuditorSchema from chapters if LLM generation fails."""
    is_kz = language == "kz"
    target_total = int(blueprint.get("total_points", 25) or 25)
    section_a_items: list[ExamMCQItem] = []
    section_b_items: list[ExamStructuredTaskItem] = []

    # 1. Section A: 5 MCQs from self_check or definitions of chapters
    for i in range(min(5, len(chapters))):
        c = chapters[i]
        q_num = i + 1
        goal = f"{grade}.{c.chapter_num}.1.1"

        if c.self_check:
            sc = c.self_check[0]
            q_text = sc.question
            corr_ans = sc.answer or "1"
            hint_text = sc.hint or (
                f"Правильный ответ: {corr_ans}" if not is_kz else f"Дұрыс жауап: {corr_ans}"
            )
        elif c.definitions:
            d = c.definitions[0]
            q_text = (
                f"Какое утверждение верно относительно понятия «{d.term}»?"
                if not is_kz
                else f"«{d.term}» ұғымына қатысты қай тұжырым дұрыс?"
            )
            corr_ans = d.definition
            hint_text = d.definition
        else:
            q_text = (
                f"Выберите верное соотношение для темы «{c.title}»"
                if not is_kz
                else f"«{c.title}» тақырыбы бойынша дұрыс қатынасты таңдаңыз"
            )
            corr_ans = "$1$"
            hint_text = "Теоретическое определение" if not is_kz else "Теориялық анықтама"

        # 4 options (A is correct)
        options = {
            "A": corr_ans,
            "B": "0",
            "C": "$-1$",
            "D": "Не существует" if not is_kz else "Анықталмаған",
        }

        section_a_items.append(
            ExamMCQItem(
                num=q_num,
                goal_code=goal,
                question=q_text,
                options=options,
                points=1,
                correct="A",
                explanation=hint_text,
            )
        )

    # 2. Section B: 3 structured multi-part tasks
    task_num = len(section_a_items) + 1
    rem_points = max(target_total - len(section_a_items), 15)
    p_task1 = rem_points // 3
    p_task2 = rem_points // 3
    p_task3 = rem_points - p_task1 - p_task2
    points_per_task = [p_task1, p_task2, p_task3]

    candidate_chaps = [c for c in chapters if c.worked_examples] or chapters

    for t_idx, pts in enumerate(points_per_task):
        chap = candidate_chaps[t_idx % len(candidate_chaps)]
        goal = f"{grade}.{chap.chapter_num}.2.1"
        ex = chap.worked_examples[0] if chap.worked_examples else None

        context_title = ex.title if ex else chap.title
        context_prob = (
            ex.problem
            if ex
            else (
                f"Дано выражение по теме «{chap.title}»."
                if not is_kz
                else f"«{chap.title}» тақырыбы бойынша өрнек берілген."
            )
        )

        pt_a = max(1, pts // 2)
        pt_b = max(1, pts - pt_a)

        step_a_desc = ex.steps[0].action if ex and ex.steps else "Примените формулу или алгоритм"
        step_a_math = ex.steps[0].math if ex and ex.steps and ex.steps[0].math else ""
        step_b_desc = ex.steps[-1].action if ex and len(ex.steps) > 1 else "Запишите итоговый ответ"
        step_b_math = ex.final_answer if ex else ""

        subtask_a = ExamSubtaskItem(
            label="a)",
            question=(
                f"Упростите выражение или выполните первый этап решения: {context_title}"
                if not is_kz
                else f"Өрнекті ықшамдаңыз немесе шешудің 1-қадамын орындаңыз: {context_title}"
            ),
            points=pt_a,
            solution=f"{step_a_desc}: {step_a_math}".strip(": "),
            descriptor=(
                f"Применил формулу — 1 б.; упростил выражение — {pt_a - 1} б."
                if not is_kz
                else f"Формуланы жазды — 1 б.; өрнекті ықшамдады — {pt_a - 1} б."
            ),
        )

        subtask_b = ExamSubtaskItem(
            label="b)",
            question=(
                "Найдите числовое значение и запишите итоговый ответ."
                if not is_kz
                else "Сандық мәнін есептеп, соңғы жауабын жазыңыз."
            ),
            points=pt_b,
            solution=f"{step_b_desc}. Ответ: {step_b_math}".strip(". "),
            descriptor=(
                f"Выполнил подстановку — 1 б.; получил верный ответ — {pt_b - 1} б."
                if not is_kz
                else f"Мәндерді қойды — 1 б.; дұрыс жауапты тапты — {pt_b - 1} б."
            ),
        )

        section_b_items.append(
            ExamStructuredTaskItem(
                num=task_num,
                goal_code=goal,
                context=context_prob,
                subtasks=[subtask_a, subtask_b],
            )
        )
        task_num += 1

    variant = ExamVariantData(
        duration_min=int(blueprint.get("duration_min", 40) or 40),
        total_points=target_total,
        section_a=section_a_items,
        section_b=section_b_items,
    )

    return ExamAuditorSchema(
        exam=variant,
        corrected_formula_sheet=[],
        corrected_glossary=[],
        qa_flags=["Сформирован резервный детерминированный вариант СОЧ"],
    )


# ===========================================================================
# Stage 4: Exam & Auditor
# ===========================================================================
async def run_exam_auditor_stage(
    blueprint: dict[str, Any],
    chapters: list[ChapterContentSchema],
    subject: str,
    grade: int,
    language: str,
) -> ExamAuditorSchema:
    """Stage 4: Synthesizes a completely new exam variant and audits formulas/glossary."""
    # Collect summary of used examples to prevent duplication
    used_examples = []
    for c in chapters:
        for ex in c.worked_examples:
            used_examples.append(f"Глава {c.chapter_num}: {ex.title} | {ex.problem[:100]}")

    total_points = int(blueprint.get("total_points", 25) or 25)

    prompt = EXAM_AUDITOR_PROMPT.format(
        subject=subject,
        grade=grade,
        language="русский" if language == "ru" else "қазақша",
        exam_blueprint_json=str(blueprint),
        used_examples_summary="\n".join(used_examples[:15]),
        total_points=total_points,
    )
    sys_prompt = "You are a senior exam auditor and chief editor. Return ONLY valid JSON adhering to the schema."
    try:
        return await _retry_chat_structured(
            ExamAuditorSchema, prompt, sys_prompt, max_tokens=4096, role="reasoning_code"
        )
    except Exception as err:
        _logger.warning(
            "[Handbook Pipeline] Stage 4 LLM failed: %s. Synthesizing deterministic exam...",
            err,
        )
        return _synthesize_deterministic_exam(
            blueprint=blueprint,
            chapters=chapters,
            subject=subject,
            grade=grade,
            language=language,
        )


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
) -> dict[str, Any]:
    """Stage 5: Deterministically validates scores, reconciles math delimiters, and cleans labels."""
    clean_lang = (language or "ru").lower().strip()

    # 1. Reconcile Exam Points Arithmetics
    exam_data = auditor_res.exam.model_dump()
    calc_total = 0

    for q in exam_data.get("section_a", []):
        calc_total += q.get("points", 1)

    for st in exam_data.get("section_b", []):
        for sub in st.get("subtasks", []):
            calc_total += sub.get("points", 1)

    # Force exact match
    exam_data["total_points"] = calc_total

    # 2. Sanitize and Normalize LaTeX Math Delimiters
    clean_chapters = []
    for c in chapters:
        c_dict = c.model_dump()
        # Normalize theory explanations
        for sec in c_dict.get("theory_sections", []):
            sec["explanation"] = normalize_latex_for_katex(sec.get("explanation", ""))
            if sec.get("derivation"):
                sec["derivation"] = normalize_latex_for_katex(sec.get("derivation", ""))
        for ex in c_dict.get("worked_examples", []):
            ex["problem"] = normalize_latex_for_katex(ex.get("problem", ""))
            ex["final_answer"] = normalize_latex_for_katex(ex.get("final_answer", ""))
            for st in ex.get("steps", []):
                st["action"] = normalize_latex_for_katex(st.get("action", ""))
        for q in c_dict.get("self_check", []):
            q["question"] = normalize_latex_for_katex(q.get("question", ""))
            q["answer"] = normalize_latex_for_katex(q.get("answer", ""))
        clean_chapters.append(c_dict)

    # 3. Assemble formula sheet and glossary (with robust backfill from chapters)
    f_sheet = list(auditor_res.corrected_formula_sheet or [])
    glossary = list(auditor_res.corrected_glossary or [])

    # Backfill formula sheet if empty or sparse
    if len(f_sheet) < 2:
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
                    f_sheet.append(
                        {
                            "section": sec_title,
                            "items": items,
                        }
                    )

    # Backfill glossary if empty or sparse
    if len(glossary) < 5:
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

    from app.html_pdf_renderer import format_points

    # Title cleanup: no hashtags, no duplicate subject
    title_clean = plan.title
    title_clean = re.sub(r"#\S+", "", title_clean).strip()
    title_clean = re.sub(
        r"^(?:математика|физика|биология|химия)\s*\d*\s*[:·-]?\s*",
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
        "study_tips": plan.study_tips,
        "spec_map": [s.model_dump() for s in plan.spec_map],
        "chapters": clean_chapters,
        "exam": exam_data,
        "exam_title": exam_title,
        "formula_sheet": f_sheet,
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
) -> bytes:
    """Runs the 5-stage publishing pipeline end-to-end and outputs KaTeX-rendered PDF."""
    from app.handbook_i18n import normalize_topic_title

    clean_topic = normalize_topic_title(topic, language=language)
    is_kz = language == "kz"
    _logger.info(
        "[Handbook Pipeline] Starting Stage 1: Architect for '%s' (raw: '%s', subject: %s, lang: %s)",
        clean_topic,
        topic,
        subject,
        language,
    )
    if on_status:
        try:
            msg = (
                f"📐 1/5 кезең: Архитектор оқу жоспары мен ТЖБ спецификациясын құруда: «{clean_topic}»..."
                if is_kz
                else f"📐 Этап 1/5: Архитектор формирует программу и спецификацию: «{clean_topic}»..."
            )
            await on_status(msg)
        except Exception:
            pass

    plan = await run_architect_stage(clean_topic, subject=subject, grade=grade, language=language)

    # Stage 2: Chapters loop with delay
    total_chapters = len(plan.chapters)
    _logger.info(
        "[Handbook Pipeline] Starting Stage 2: Chapter Writer for %d chapters", total_chapters
    )
    generated_chapters: list[ChapterContentSchema] = []
    chapter_figures_bytes: dict[int, tuple[str, bytes]] = {}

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
        chapter_content = await run_chapter_writer_stage(
            c_dict,
            subject=subject,
            grade=grade,
            language=language,
            teacher_context=teacher_context,
        )
        generated_chapters.append(chapter_content)

        # Stage 3: Visual coder for planned visual in this chapter
        if chap_plan.planned_visuals:
            vis_spec = chap_plan.planned_visuals[0]
            _logger.info("[Handbook Pipeline] Generating visual: %s", vis_spec.description)
            if on_status:
                try:
                    msg = (
                        f"📊 3/5 кезең: Математикалық сызба генерациялануда: «{vis_spec.caption}»..."
                        if is_kz
                        else f"📊 Этап 3/5: Генерация графика: «{vis_spec.caption}»..."
                    )
                    await on_status(msg)
                except Exception:
                    pass

            png_bytes: bytes | None = None
            try:
                png_bytes = await run_visual_coder_stage(
                    vis_spec.description,
                    subject=subject,
                    language=language,
                )
            except Exception as e:
                _logger.warning(
                    "[Handbook Pipeline] Visual coder exception for ch %d: %s",
                    chap_plan.chapter_num,
                    e,
                )

            # Fallback to deterministic academic plot if visual coder was unable to generate
            if not png_bytes and subject == "Математика":
                try:
                    from app.academic_plotter import plot_trigonometric_waves, plot_unit_circle

                    desc_lower = (vis_spec.description + " " + vis_spec.caption).lower()
                    if (
                        "окружност" in desc_lower
                        or "дөңгелек" in desc_lower
                        or "радиан" in desc_lower
                    ):
                        png_bytes = plot_unit_circle(lang=language)
                    else:
                        png_bytes = plot_trigonometric_waves(lang=language)
                except Exception as e:
                    _logger.warning("[Handbook Pipeline] Deterministic plot fallback failed: %s", e)

            if png_bytes:
                chapter_figures_bytes[chap_plan.chapter_num] = (vis_spec.caption, png_bytes)

    # Cover Overview Visual (generate distinct overview)
    cover_png_bytes: bytes | None = None
    try:
        from app.academic_plotter import generate_cover_overview_image

        cover_png_bytes = generate_cover_overview_image(subject, clean_topic, lang=language)
    except Exception as e:
        _logger.warning("Cover visual generation skipped: %s", e)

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
        subject=subject,
        grade=grade,
        language=language,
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
        subject=subject,
        grade=grade,
    )

    # Render via Playwright + KaTeX
    pdf_bytes = await render_handbook_pdf_playwright(
        assembled_data,
        cover_image_bytes=cover_png_bytes,
        chapter_figures_bytes=chapter_figures_bytes,
        language=language,
    )

    _logger.info("[Handbook Pipeline] Successfully generated PDF (%d bytes)", len(pdf_bytes))
    return pdf_bytes
