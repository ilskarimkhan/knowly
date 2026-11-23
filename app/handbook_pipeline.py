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
    PlannedVisualSpec,
    detect_subject_profile,
)
from app.html_pdf_renderer import normalize_latex_for_katex, render_handbook_pdf_playwright
from app.latex_sanitizer import sanitize_markdown_and_latex
from app.math_verifier import audit_chapter_math
from app.prompts import (
    ARCHITECT_PROMPT,
    CHAPTER_WRITER_PROMPT,
    EXAM_SECTION_A_PROMPT,
    EXAM_SECTION_B_PROMPT,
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
) -> HandbookPlanSchema:
    """Stage 1: Generates strict curriculum plan and visual blueprints."""
    profile_enum = detect_subject_profile(topic=topic, subject=subject)
    subject_profile = profile_enum.value

    prompt = ARCHITECT_PROMPT.format(
        topic=topic,
        subject=subject,
        grade=grade,
        language="русский" if language == "ru" else "қазақша",
        subject_profile=subject_profile,
    )
    sys_prompt = "You are an elite academic curriculum architect. Return ONLY valid JSON adhering to the schema."
    plan: HandbookPlanSchema = await _retry_chat_structured(HandbookPlanSchema, prompt, sys_prompt)

    plan.subject_profile = plan.subject_profile or subject_profile
    if not plan.short_slug:
        safe_s = re.sub(r"[^\w]", "_", subject.lower())
        safe_t = re.sub(r"[^\w]", "_", topic.lower())
        plan.short_slug = f"{safe_s}_{grade}_{safe_t}".strip("_")[:45]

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
                                visual_tool="matplotlib_plot",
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
        elif subject_profile == "natural_science" or any(
            k in clean_t for k in ("нейрон", "жүйке", "синапс", "нерв")
        ):
            canonical_titles_ru = [
                (
                    "Строение нейрона и классификация нервных клеток",
                    "Сома, дендриты, аксон, миелиновая оболочка и типы нейронов",
                ),
                (
                    "Потенциал покоя и механизмы ионного транспорта",
                    "Калиево-натриевый насос, ионные каналы и поляризация мембраны",
                ),
                (
                    "Потенциал действия и проведение нервного импульса",
                    "Деполяризация, реполяризация, рефрактерный период и сальтаторное проведение",
                ),
                (
                    "Строение и молекулярный механизм химического синапса",
                    "Пресинаптическая мембрана, везикулы, медиаторы и постсинаптические рецепторы",
                ),
                (
                    "Электрические синапсы и нейромедиаторы (ацетилхолин, ГАМК, норадреналин)",
                    "Сравнительный анализ химической и электрической передачи, возбуждающие и тормозные медиаторы",
                ),
                (
                    "Нейротоксины, фармакология и регуляция синаптической передачи",
                    "Влияние блокираторов каналов (ТТХ), ядов и лекарственных веществ на синапсы",
                ),
            ]
            canonical_titles_kz = [
                (
                    "Нейронның құрылысы және жүйке жасушаларының жіктелуі",
                    "Сома, дендриттер, аксон, миелин қабығы және нейрон түрлері",
                ),
                (
                    "Тыныштық потенциалы және иондық тасымалдау механизмдері",
                    "Калий-натрий сорғысы, иондық өзектер және мембрана поляризациясы",
                ),
                (
                    "Әрекет потенциалы және жүйке импульсінің өткізілуі",
                    "Деполяризация, реполяризация, рефрактерлік кезең және секірмелі өткізгіштік",
                ),
                (
                    "Химиялық синапстың құрылысы мен молекулалық механизмі",
                    "Пресинапстық мембрана, медиаторлар және постсинапстық рецепторлар",
                ),
                (
                    "Электрлік синапстар және нейромедиаторлар (ацетилхолин, ГАМҚ)",
                    "Химиялық және электрлік берілісті салыстыру",
                ),
                (
                    "Нейротоксиндер және синапстық берілісті реттеу",
                    "Токсиндер мен дәрілік заттардың әсер ету механизмдері",
                ),
            ]
            source_titles = canonical_titles_kz if is_kz else canonical_titles_ru
            new_chapters = []
            tools = [
                "web_image",
                "svg_diagram",
                "matplotlib_plot",
                "web_image",
                "svg_diagram",
                "matplotlib_plot",
            ]
            archetypes = ["", "", "action_potential", "", "", "conduction_velocity"]
            queries = [
                ["motor neuron structure diagram", "neuron anatomy labels"],
                [],
                [],
                ["synapse diagram labeled", "chemical synapse neurotransmitter"],
                [],
                [],
            ]
            must_shows = [
                "сома, дендриты, аксон, миелиновая оболочка",
                "",
                "",
                "синаптическая щель, везикулы, рецепторы",
                "",
                "",
            ]
            for c_idx, (c_t, c_g) in enumerate(source_titles, 1):
                t_tool = tools[c_idx - 1]
                t_arch = archetypes[c_idx - 1]
                t_q = queries[c_idx - 1]
                t_ms = must_shows[c_idx - 1]
                new_chapters.append(
                    ChapterPlanItem(
                        chapter_num=c_idx,
                        title=c_t,
                        goal=c_g,
                        subtopics=[f"Раздел {c_idx}.1", f"Раздел {c_idx}.2"],
                        required_tables=["Сравнительная таблица структур"],
                        planned_visuals=[
                            PlannedVisualSpec(
                                visual_id=f"fig_{c_idx}",
                                visual_tool=t_tool,
                                type="image"
                                if t_tool == "web_image"
                                else ("svg" if t_tool == "svg_diagram" else "matplotlib"),
                                chart_archetype=t_arch,
                                search_queries=t_q,
                                must_show=t_ms,
                                description=f"Иллюстрация: {c_t}",
                                caption=f"Строение и процесс: {c_t}",
                            )
                        ],
                        example_types=[
                            "Базовый пример анализа",
                            "Типовой кейс СОЧ",
                            "Анализ эксперимента",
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
    covered_memory_summary: str = "Отсутствует (первая глава)",
    subject_profile: str = "quantitative",
) -> ChapterContentSchema:
    """Stage 2: Generates a single comprehensive chapter with anti-duplication memory and mathematical auditing."""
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
        covered_memory_summary=covered_memory_summary or "Отсутствует",
        subject_profile=subject_profile,
    )
    sys_prompt = f"You are a master teacher in {subject}. Write deeply rigorous, textbook-quality content in JSON."
    raw_chapter: ChapterContentSchema = await _retry_chat_structured(
        ChapterContentSchema, prompt, sys_prompt
    )
    raw_chapter.chapter_num = c_num
    if not raw_chapter.title or raw_chapter.title in (
        "Раздел 1",
        "Название главы",
        f"Глава {c_num}",
    ):
        raw_chapter.title = c_title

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
    """Deterministically builds a high-standard SOCH variant with plausible distractors and multi-part tasks."""
    is_kz = language == "kz"
    target_total = int(blueprint.get("total_points", 30) or 30)
    section_a_items: list[ExamMCQItem] = []
    section_b_items: list[ExamStructuredTaskItem] = []

    # Trigonometric mathematical distractors pool
    distractor_pools = [
        [r"$\frac{1}{2}$", r"$-\frac{1}{2}$", r"$\frac{\sqrt{3}}{2}$", r"$-\frac{\sqrt{3}}{2}$"],
        [r"$\frac{\sqrt{2}}{2}$", r"$-\frac{\sqrt{2}}{2}$", r"$1$", r"$-1$"],
        [r"$\frac{\sqrt{3}}{3}$", r"$\sqrt{3}$", r"$1$", r"$-\sqrt{3}$"],
        [r"$1$", r"$\sin^2 x$", r"$\cos^2 x$", r"$0$"],
        [r"$\sin \alpha$", r"$-\sin \alpha$", r"$\cos \alpha$", r"$-\cos \alpha$"],
        [
            r"$\operatorname{tg} \alpha$",
            r"$-\operatorname{tg} \alpha$",
            r"$\operatorname{ctg} \alpha$",
            r"$-\operatorname{ctg} \alpha$",
        ],
        [r"$\frac{2\pi}{3}$", r"$\frac{5\pi}{6}$", r"$\frac{3\pi}{4}$", r"$\pi$"],
        [
            r"$2 \sin \alpha \cos \alpha$",
            r"$\cos^2 \alpha - \sin^2 \alpha$",
            r"$1 - 2\sin^2 \alpha$",
            r"$2\cos^2 \alpha - 1$",
        ],
    ]

    num_chaps = max(1, len(chapters))
    if "section_a_count" in blueprint and int(blueprint["section_a_count"]) > 0:
        target_a_count = int(blueprint["section_a_count"])
    else:
        target_a_count = min(8, len(chapters))

    for i in range(target_a_count):
        c = chapters[i % num_chaps]
        q_num = i + 1
        goal = f"{grade}.{c.chapter_num}.1"
        pool = distractor_pools[i % len(distractor_pools)]
        corr_ans = pool[0]

        if subject_profile == "natural_science":
            sc_idx = i // num_chaps
            if c.self_check and sc_idx < len(c.self_check):
                sc = c.self_check[sc_idx]
                q_text = sc.question
                corr_ans = sc.answer or "Соответствует физиологической закономерности"
                alt_opts = []
                for step_offset in (1, 2, 3):
                    other_c = chapters[(i + step_offset) % num_chaps]
                    if other_c.definitions:
                        alt_opts.append(other_c.definitions[0].term)
                    elif other_c.self_check:
                        alt_opts.append(other_c.self_check[0].answer)
                while len(alt_opts) < 3:
                    alt_opts.append(f"Процесс регулируется ионами Ca2+ и АТФ ({len(alt_opts)})")
                all_opts = [corr_ans] + alt_opts[:3]
            elif c.definitions:
                d = c.definitions[0]
                q_text = (
                    f"Какое утверждение верно отражает функцию и значение структуры «{d.term}»?"
                    if not is_kz
                    else f"«{d.term}» құрылымының қызметі мен маңызына қай тұжырым сәйкес келеді?"
                )
                corr_ans = d.definition
                alt_defs = []
                for step_offset in (1, 2, 3):
                    other_c = chapters[(i + step_offset) % num_chaps]
                    if other_c.definitions:
                        alt_defs.append(other_c.definitions[0].definition)
                while len(alt_defs) < 3:
                    alt_defs.append(
                        "Обеспечивает пассивный транспорт веществ по градиенту концентрации"
                    )
                all_opts = [corr_ans] + alt_defs[:3]
            else:
                q_text = (
                    f"Укажите правильное утверждение по теме «{c.title}»"
                    if not is_kz
                    else f"«{c.title}» тақырыбы бойынша дұрыс тұжырымды таңдаңыз"
                )
                corr_ans = f"Функциональная роль процесса в теме «{c.title}»"
                all_opts = [
                    corr_ans,
                    "Процесс протекает без участия мембранных транспортных белков",
                    "Зависит исключительно от внеклеточной концентрации ионов магния",
                    "Блокируется при повышении температуры среды выше нуля",
                ]
        else:
            if c.self_check:
                sc = c.self_check[0]
                q_text = sc.question
                corr_ans = sc.answer or pool[0]
                all_opts = [corr_ans] + [v for v in pool if v != corr_ans][:3]
            elif c.definitions:
                d = c.definitions[0]
                q_text = (
                    f"Какое утверждение верно относительно понятия «{d.term}»?"
                    if not is_kz
                    else f"«{d.term}» ұғымына қатысты қай тұжырым дұрыс?"
                )
                corr_ans = d.definition
                all_opts = [
                    corr_ans,
                    "Периодическая функция с периодом $\\pi$",
                    "Определено только для углов I четверти",
                    "Принимает строго положительные значения",
                ]
            else:
                q_text = (
                    f"Укажите верное соотношение для темы «{c.title}»"
                    if not is_kz
                    else f"«{c.title}» тақырыбы бойынша дұрыс тепе-теңдікті таңдаңыз"
                )
                all_opts = pool

        item = ExamMCQItem(
            num=q_num,
            goal_code=goal,
            question=q_text,
            options={
                "A": all_opts[0],
                "B": all_opts[1] if len(all_opts) > 1 else pool[1],
                "C": all_opts[2] if len(all_opts) > 2 else pool[2],
                "D": all_opts[3] if len(all_opts) > 3 else pool[3],
            },
            points=1,
            correct="A",
            explanation=f"Обоснование: правильный ответ {corr_ans}"
            if not is_kz
            else f"Негіздеме: дұрыс жауап {corr_ans}",
        )
        section_a_items.append(_shuffle_mcq_options(item))

    # Section B: 3 or 4 structured tasks based on target points
    task_num = len(section_a_items) + 1
    rem_points = max(target_total - len(section_a_items), 15)
    num_b_tasks = 3 if target_total <= 25 else 4
    base_p = rem_points // num_b_tasks
    p_tasks = [base_p] * (num_b_tasks - 1) + [rem_points - base_p * (num_b_tasks - 1)]

    candidate_chaps = [c for c in chapters if c.worked_examples] or chapters
    for t_idx, pts in enumerate(p_tasks):
        chap = candidate_chaps[t_idx % len(candidate_chaps)]
        goal = f"{grade}.{chap.chapter_num}.2"
        ex = chap.worked_examples[0] if chap.worked_examples else None

        pt_a = max(1, pts // 2)
        pt_b = max(1, pts - pt_a)

        if subject_profile == "natural_science":
            clean_context = (
                f"В ходе биологического исследования анализировался механизм протекания процесса в теме «{chap.title}»."
                if not is_kz
                else f"Биологиялық зерттеу барысында «{chap.title}» тақырыбындағы үдерістің өту механизмі зерттелді."
            )
            subtask_a = ExamSubtaskItem(
                label="a)",
                question=(
                    f"Укажите ключевые структуры и клеточные элементы, участвующие в процессе «{chap.title}», и опишите их функцию."
                    if not is_kz
                    else f"«{chap.title}» үдерісіне қатысатын негізгі құрылымдар мен жасушалық элементтерді көрсетіп, олардың қызметін сипаттаңыз."
                ),
                points=pt_a,
                solution=(
                    f"Ключевые структуры: {', '.join(d.term for d in chap.definitions[:3]) or 'мембранные белки и рецепторы'}. Они обеспечивают специфическое связывание и проведение сигнала."
                ),
                descriptor=(
                    f"Указал основные структуры — 1 б.; описал функциональную роль — {pt_a - 1} б."
                    if not is_kz
                    else f"Негізгі құрылымдарды көрсетті — 1 б.; қызметін сипаттады — {pt_a - 1} б."
                ),
            )
            subtask_b = ExamSubtaskItem(
                label="b)",
                question=(
                    "Объясните физиологический механизм процесса и спрогнозируйте последствия введения специфического ингибитора (токсина)."
                    if not is_kz
                    else "Үдерістің физиологиялық механизмін түсіндіріңіз және арнайы ингибитор (токсин) енгізу салдарын болжаңыз."
                ),
                points=pt_b,
                solution=(
                    "Ингибитор блокирует ионные каналы или связывание нейромедиатора с рецептором, вследствие чего генерация и проведение потенциала действия прекращаются."
                ),
                descriptor=(
                    f"Объяснил механизм регуляции — 1 б.; дал научный прогноз последствий — {pt_b - 1} б."
                    if not is_kz
                    else f"Реттелу механизмін түсіндірді — 1 б.; салдарына ғылыми болжам жасады — {pt_b - 1} б."
                ),
            )
        else:
            clean_context = (
                ex.problem if ex else f"Дано тригонометрическое выражение по теме «{chap.title}»."
            )
            clean_context = re.sub(
                r"\(ответ[^\)]*\)", "", clean_context, flags=re.IGNORECASE
            ).strip()

            subtask_a = ExamSubtaskItem(
                label="a)",
                question=(
                    f"Упростите выражение, используя формулы главы {chap.chapter_num}."
                    if not is_kz
                    else f"{chap.chapter_num}-тарау формулаларын қолданып өрнекті ықшамдаңыз."
                ),
                points=pt_a,
                solution=ex.steps[0].math if ex and ex.steps else r"\sin^2 x + \cos^2 x = 1",
                descriptor=(
                    f"Записал верную формулу — 1 б.; выполнил тождественное преобразование — {pt_a - 1} б."
                    if not is_kz
                    else f"Формуланы жазды — 1 б.; өрнекті ықшамдады — {pt_a - 1} б."
                ),
            )

            subtask_b = ExamSubtaskItem(
                label="b)",
                question=(
                    "Вычислите точное числовое значение выражения."
                    if not is_kz
                    else "Өрнектің нақты сандық мәнін есептеңіз."
                ),
                points=pt_b,
                solution=f"Ответ: {ex.final_answer}" if ex else "Ответ: 1",
                descriptor=(
                    f"Выполнил подстановку — 1 б.; получил верный окончательный ответ — {pt_b - 1} б."
                    if not is_kz
                    else f"Мәндерді қойды — 1 б.; соңғы жауапты тапты — {pt_b - 1} б."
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
) -> ExamAuditorSchema:
    """Stage 4: Synthesizes brand-new exam split into Section A (MCQs) and Section B (Structured)."""
    used_examples = []
    for c in chapters:
        for ex in c.worked_examples:
            used_examples.append(f"Глава {c.chapter_num}: {ex.title} | {ex.problem[:100]}")

    target_total = int(blueprint.get("total_points", 30) or 30)
    section_a_target_count = min(10, max(5, target_total // 3))
    section_b_points = target_total - section_a_target_count
    start_b_task = section_a_target_count + 1
    end_b_task = start_b_task + 3  # 4 structured tasks

    # 1. Generate Section A (MCQs)
    prompt_a = EXAM_SECTION_A_PROMPT.format(
        subject=subject,
        grade=grade,
        language="русский" if language == "ru" else "қазақша",
        subject_profile=subject_profile,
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
        subject=subject,
        grade=grade,
        language="русский" if language == "ru" else "қазақша",
        subject_profile=subject_profile,
        section_b_points=section_b_points,
        used_examples_summary="\n".join(used_examples[:12]),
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

    # If either section failed, synthesize high quality fallback
    if not section_a_items or not section_b_items:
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
        if not section_b_items:
            section_b_items = synth.exam.section_b

    # Arithmetics reconciliation
    calc_total = sum(q.points for q in section_a_items)
    for st in section_b_items:
        calc_total += sum(sub.points for sub in st.subtasks)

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


# Canonical dictionary mapping for trilingual glossary cleanup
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
        if idx_c < len(plan.chapters):
            plan_ch = plan.chapters[idx_c]
            if not c_dict.get("title") or c_dict.get("title") in (
                "Раздел 1",
                "Название главы",
                f"Глава {c_num}",
            ):
                c_dict["title"] = plan_ch.title
        c_title = c_dict.get("title", f"Глава {c_num}")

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

        # Chapter Completeness Audit
        sec_list = c_dict.get("theory_sections", [])
        if len(sec_list) < 2:
            sec_list.append(
                {
                    "subheading": f"{c_num}.2 Применение и следствия темы «{c_title}»",
                    "explanation": f"Теоретические свойства и практическое применение основных положений темы «{c_title}».",
                    "formulas": [],
                    "tables": [],
                }
            )
            c_dict["theory_sections"] = sec_list

        ex_list = c_dict.get("worked_examples", [])
        if len(ex_list) < 2:
            if subject_profile == "natural_science":
                ex_list.append(
                    {
                        "title": f"Анализ биологического механизма (Глава {c_num})",
                        "points": 3,
                        "problem": f"Проанализируйте взаимосвязь строения и функции в процессе «{c_title}».",
                        "steps": [
                            {
                                "action": "Идентификация ключевых структурных компонентов",
                                "math": "",
                                "point_award": 1,
                            },
                            {
                                "action": "Объяснение физиологического механизма процесса",
                                "math": "",
                                "point_award": 2,
                            },
                        ],
                        "final_answer": "Функциональная адаптация и физиологическая роль обоснованы.",
                    }
                )
            else:
                ex_list.append(
                    {
                        "title": f"Типовой пример СОЧ (Глава {c_num})",
                        "points": 3,
                        "problem": f"Примените ключевые формулы раздела «{c_title}» для вычисления значений выражений.",
                        "steps": [
                            {
                                "action": "Преобразование выражения по базовой формуле",
                                "math": r"\sin^2 x + \cos^2 x = 1",
                                "point_award": 1,
                            },
                            {
                                "action": "Подстановка числовых значений и получение ответа",
                                "math": r"x = \frac{\pi}{6}",
                                "point_award": 2,
                            },
                        ],
                        "final_answer": r"x = \frac{\pi}{6}",
                    }
                )
            c_dict["worked_examples"] = ex_list

        rem_list = c_dict.get("remember_box", [])
        if not rem_list:
            if subject_profile == "natural_science":
                c_dict["remember_box"] = [
                    f"Строение клеточных структур в теме «{c_title}» строго обуславливает их функцию.",
                    "Учитывайте градиенты концентрации ионов и зависимость процессов от энергии АТФ.",
                ]
            else:
                c_dict["remember_box"] = [
                    f"Всегда проверяйте знаки функций в соответствующей четверти при работе с темой «{c_title}».",
                    "Обращайте внимание на область допустимых значений и единицы измерения углов (радианы/градусы).",
                ]

        trap_list = c_dict.get("common_traps", [])
        if not trap_list:
            if subject_profile == "natural_science":
                c_dict["common_traps"] = [
                    {
                        "mistake": "Путаница между активным транспортом (с затратой АТФ) и пассивной диффузией через каналы.",
                        "correction": "Всегда проверять направление перемещения ионов относительно градиента концентрации.",
                    }
                ]
            else:
                c_dict["common_traps"] = [
                    {
                        "mistake": "Игнорирование знака четверти или потеря корней при извлечении квадрата.",
                        "correction": "Всегда определять четверть для угла и помнить, что корни тригонометрического уравнения могут иметь знак ±.",
                    }
                ]

        sc_list = c_dict.get("self_check", [])
        if len(sc_list) < 2:
            if subject_profile == "natural_science":
                sc_list.append(
                    {
                        "id": f"{c_num}.{len(sc_list) + 1}",
                        "question": f"Какова физиологическая роль ключевых структур в теме «{c_title}»?",
                        "hint": "Вспомните фазы процесса и участвующие мембранные белки.",
                        "answer": "Обеспечение направленного транспорта и проведение регуляторного сигнала.",
                    }
                )
            else:
                sc_list.append(
                    {
                        "id": f"{c_num}.{len(sc_list) + 1}",
                        "question": f"Вычислите значение тригонометрического выражения по теме «{c_title}».",
                        "hint": "Используйте основные тождества и формулы приведения.",
                        "answer": r"\frac{1}{2}",
                    }
                )
            c_dict["self_check"] = sc_list

        clean_chapters.append(c_dict)

    # 3. Deterministic Specification Map (Synchronized with Real Chapters & Exam Tasks)
    spec_rows = []
    num_chaps = max(1, len(clean_chapters))
    chap_tasks: dict[int, list[tuple[str, int]]] = {i: [] for i in range(1, num_chaps + 1)}

    for q in exam_data.get("section_a", []):
        q_num = q.get("num", 1)
        c_target = ((q_num - 1) % num_chaps) + 1
        chap_tasks[c_target].append((f"№{q_num}", q.get("points", 1)))

    for st in exam_data.get("section_b", []):
        st_num = st.get("num", 1)
        st_pts = sum(sub.get("points", 1) for sub in st.get("subtasks", []))
        c_target = ((st_num - 1) % num_chaps) + 1
        chap_tasks[c_target].append((f"№{st_num}", st_pts))

    for ch in clean_chapters:
        c_num = ch.get("chapter_num", 1)
        t_list = chap_tasks.get(c_num, [])
        if not t_list:
            t_str = f"№{c_num}"
            pts = 1
        else:
            t_str = ", ".join(t[0] for t in t_list)
            pts = sum(t[1] for t in t_list)

        spec_rows.append(
            {
                "goal_code": f"{grade}.{c_num}.1",
                "skill": ch.get("title", f"Глава {c_num}"),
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

    # Build structures summary for natural science/humanities or if no formulas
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
                    structures_sheet.append(
                        {
                            "section": f"{ch_num}. {tbl.get('title', ch_title)}",
                            "type": "table",
                            "headers": tbl.get("headers", []),
                            "rows": tbl.get("rows", []),
                        }
                    )
                    tbl_found = True
            if not tbl_found and c_dict.get("definitions"):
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

    # Backfill and Clean Glossary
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

    # Clean and canonicalize glossary terms
    cleaned_glossary = []
    seen_gloss = set()
    for g in glossary:
        cg = clean_glossary_term(g)
        kz_term = (cg.get("kz") or "").strip().lower()
        if kz_term in TRILINGUAL_KZ_CANONICAL:
            cg["kz"] = TRILINGUAL_KZ_CANONICAL[kz_term]
        g_key = (cg.get("ru") or cg.get("kz") or "").lower()
        if g_key and g_key not in seen_gloss:
            seen_gloss.add(g_key)
            cleaned_glossary.append(cg)
    glossary = cleaned_glossary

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

    # Stage 2: Chapters loop with anti-duplication memory
    total_chapters = len(plan.chapters)
    _logger.info(
        "[Handbook Pipeline] Starting Stage 2: Chapter Writer for %d chapters", total_chapters
    )
    generated_chapters: list[ChapterContentSchema] = []
    chapter_figures_bytes: dict[int, tuple[str, bytes]] = {}
    covered_memory: dict[str, list[str]] = {"definitions": [], "formulas": []}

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
            subject=subject,
            grade=grade,
            language=language,
            teacher_context=teacher_context,
            covered_memory_summary=cov_summary,
            subject_profile=plan.subject_profile or "quantitative",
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
                subject=subject,
                subject_profile=plan.subject_profile or "quantitative",
                language=language,
            )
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
            (item[0], item[1]) for item in chapter_figures_bytes.values() if item[1] is not None
        ]
        if len(figures_list) >= 2:
            cover_png_bytes = compose_cover_grid_from_chapter_figures(
                figures_list, subject=subject, topic=clean_topic, lang=language
            )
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
        subject_profile=plan.subject_profile or "quantitative",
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
        subject_profile=plan.subject_profile or "quantitative",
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
