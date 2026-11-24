"""tests/test_complete_handbook_pipeline.py - Verification suite for multi-stage handbook pipeline.

Tests:
1. Pydantic schema validation for Architect, Chapter Writer, and Exam Auditor.
2. Math points sum reconciliation in validator.
3. End-to-end HTML + Jinja2 + KaTeX + Playwright rendering.
4. Text extraction auditing: zero raw LaTeX delimiters, zero physics leaks in math, zero tofu.
"""

import io
import unittest

import pypdf

from app.handbook_pipeline import (
    _synthesize_deterministic_exam,
    validate_and_reconcile_handbook,
)
from app.handbook_schema import (
    ChapterContentSchema,
    ChapterPlanItem,
    CommonTrapItem,
    DefinitionItem,
    ExamAuditorSchema,
    ExamBlueprint,
    ExamBlueprintTask,
    ExamMCQItem,
    ExamStructuredTaskItem,
    ExamSubtaskItem,
    ExamVariantData,
    HandbookPlanSchema,
    PlannedVisualSpec,
    SelfCheckItem,
    SolutionStepItem,
    SpecMapItem,
    TheoryFormula,
    TheorySection,
    WorkedExampleItem,
)
from app.html_pdf_renderer import (
    format_points,
    normalize_latex_for_katex,
    render_handbook_pdf_playwright,
)


class TestCompleteHandbookPipeline(unittest.IsolatedAsyncioTestCase):
    def test_format_points_grammar(self):
        # Russian declensions
        self.assertEqual(format_points(1, "ru"), "1 балл")
        self.assertEqual(format_points(2, "ru"), "2 балла")
        self.assertEqual(format_points(4, "ru"), "4 балла")
        self.assertEqual(format_points(5, "ru"), "5 баллов")
        self.assertEqual(format_points(11, "ru"), "11 баллов")
        self.assertEqual(format_points(14, "ru"), "14 баллов")
        self.assertEqual(format_points(21, "ru"), "21 балл")
        self.assertEqual(format_points(22, "ru"), "22 балла")
        self.assertEqual(format_points(25, "ru"), "25 баллов")

        # Kazakh (invariant)
        self.assertEqual(format_points(1, "kz"), "1 балл")
        self.assertEqual(format_points(2, "kz"), "2 балл")
        self.assertEqual(format_points(5, "kz"), "5 балл")

    def test_normalize_latex_delimiters(self):
        raw = r"Пусть \(\sin 75^\circ = \sin(45^\circ + 30^\circ)\). Вычислим: \[\frac{\sqrt{6} + \sqrt{2}}{4}\]"
        res = normalize_latex_for_katex(raw)
        self.assertNotIn(r"\(", res)
        self.assertNotIn(r"\)", res)
        self.assertNotIn(r"\[", res)
        self.assertNotIn(r"\]", res)
        self.assertIn("$", res)
        self.assertIn("$$", res)

        # Test nested fractions outside math mode
        nested_bare = r"Обоснование: правильный ответ -\frac{\sqrt{2}}{2}"
        res_nested = normalize_latex_for_katex(nested_bare)
        self.assertIn(r"$-\frac{\sqrt{2}}{2}$", res_nested)

        # Test dangling dollar at the end
        dangling = r"Обоснование: правильный ответ -2\sin\frac{3x}{2}$"
        res_dangling = normalize_latex_for_katex(dangling)
        self.assertIn(r"$-2\sin\frac{3x}{2}$", res_dangling)
        self.assertEqual(res_dangling.count("$") % 2, 0)

    def test_points_sum_reconciliation(self):
        plan = HandbookPlanSchema(
            title="Математика 10: Тригонометрия",
            subtitle="Полный курс",
            study_tips=["Учите формулы приведения", "Используйте единичную окружность"],
            spec_map=[
                SpecMapItem(
                    goal_code="10.2.1.1",
                    skill="Формулы сложения",
                    chapter_num=1,
                    task_numbers="№1",
                    points=1,
                ),
                SpecMapItem(
                    goal_code="10.2.1.2",
                    skill="Формулы двойного угла",
                    chapter_num=2,
                    task_numbers="№2",
                    points=4,
                ),
            ],
            chapters=[
                ChapterPlanItem(
                    chapter_num=1,
                    title="Тригонометрические функции числового аргумента",
                    goal="Определение тригонометрических функций",
                    subtopics=["Синус и косинус", "Тангенс и котангенс"],
                    planned_visuals=[
                        PlannedVisualSpec(
                            visual_id="v1",
                            description="Единичная окружность",
                            caption="Единичная окружность",
                        )
                    ],
                )
            ],
            exam_blueprint=ExamBlueprint(
                duration_min=40,
                total_points=35,  # Deliberately mismatched blueprint
                section_a_count=1,
                section_a_points_each=1,
                section_b_tasks=[
                    ExamBlueprintTask(task_num=2, chapter_num=1, topic="Тригонометрия", points=4)
                ],
            ),
        )

        chapters = [
            ChapterContentSchema(
                chapter_num=1,
                title="Тригонометрические функции",
                learning_goal="Изучение базовых понятий",
                definitions=[
                    DefinitionItem(
                        term="Синус", definition="Отношение противолежащего катета к гипотенузе"
                    )
                ],
                theory_sections=[
                    TheorySection(
                        subheading="1.1 Определение",
                        explanation=r"Значения $\sin\alpha$ и $\cos\alpha$ на единичной окружности.",
                        formulas=[
                            TheoryFormula(
                                name="Основное тождество",
                                latex=r"\sin^2\alpha + \cos^2\alpha = 1",
                                meaning="Связь",
                            )
                        ],
                    )
                ],
                remember_box=["Радиус единичной окружности всегда равен 1."],
                common_traps=[
                    CommonTrapItem(
                        mistake="Путаница знаков во 2 четверти",
                        correction="Синус положителен, косинус отрицателен",
                    )
                ],
                worked_examples=[
                    WorkedExampleItem(
                        title="Вычисление значений",
                        points=2,
                        problem="Вычислите $\\cos 120^\\circ$.",
                        steps=[
                            SolutionStepItem(
                                action="Применим формулу приведения",
                                math=r"\cos(180^\circ - 60^\circ) = -\cos 60^\circ",
                                point_award=1,
                            ),
                            SolutionStepItem(
                                action="Запишем табличное значение",
                                math=r"-\frac{1}{2}",
                                point_award=1,
                            ),
                        ],
                        final_answer=r"-\frac{1}{2}",
                    )
                ],
                self_check=[
                    SelfCheckItem(
                        id="1.1",
                        question="Найдите $\\sin 90^\\circ$.",
                        hint="Верхняя точка окружности",
                        answer="1",
                    )
                ],
                glossary_terms=[{"kz": "Синус", "ru": "Синус", "en": "Sine"}],
            )
        ]

        auditor_res = ExamAuditorSchema(
            exam=ExamVariantData(
                duration_min=40,
                total_points=5,  # Actual sum: 1 MCQ (1) + 1 Subtask (2) = 3 points
                section_a=[
                    ExamMCQItem(
                        num=1,
                        goal_code="10.2.1.1",
                        question=r"Чему равен $\sin 30^\circ$?",
                        options={
                            "A": r"$\frac{1}{2}$",
                            "B": r"$\frac{\sqrt{3}}{2}$",
                            "C": "1",
                            "D": "0",
                        },
                        points=1,
                        correct="A",
                        explanation="Табличное значение",
                    )
                ],
                section_b=[
                    ExamStructuredTaskItem(
                        num=2,
                        goal_code="10.2.1.2",
                        context="Дано тригонометрическое уравнение.",
                        subtasks=[
                            ExamSubtaskItem(
                                label="a)",
                                question="Найдите корни уравнения на отрезке.",
                                points=2,
                                solution=r"x = \frac{\pi}{6}",
                                descriptor="Верно применил формулу (1 б), нашел корень (1 б)",
                            )
                        ],
                    )
                ],
            ),
            corrected_formula_sheet=[
                {
                    "section": "Основные формулы",
                    "items": [{"name": "Тождество", "latex": r"\sin^2\alpha+\cos^2\alpha=1"}],
                }
            ],
            corrected_glossary=[{"kz": "Период", "ru": "Период", "en": "Period"}],
        )

        reconciled = validate_and_reconcile_handbook(plan, chapters, auditor_res, language="ru")

        # Arithmetic check: 1 + 2 = 3
        self.assertEqual(reconciled["exam"]["total_points"], 3)
        self.assertIn("3 балла", reconciled["exam_title"])
        self.assertNotIn("35 баллов", reconciled["exam_title"])

    async def test_end_to_end_playwright_handbook_render(self):
        plan = HandbookPlanSchema(
            title="Тригонометрия: функции и свойства",
            subtitle="Учебное пособие для подготовки к СОЧ",
            study_tips=["Учите формулы приведения", "Применяйте единичную окружность"],
            spec_map=[
                SpecMapItem(
                    goal_code="10.2.1.1",
                    skill="Формулы сложения",
                    chapter_num=1,
                    task_numbers="№1",
                    points=1,
                ),
                SpecMapItem(
                    goal_code="10.2.1.2",
                    skill="Формулы приведения",
                    chapter_num=2,
                    task_numbers="№2",
                    points=2,
                ),
            ],
            chapters=[
                ChapterPlanItem(
                    chapter_num=1,
                    title="Тригонометрические функции",
                    goal="Определение функций числового аргумента",
                    subtopics=["Синус и косинус", "Тангенс и котангенс"],
                ),
                ChapterPlanItem(
                    chapter_num=2,
                    title="Формулы сложения и приведения",
                    goal="Преобразование тригонометрических выражений",
                    subtopics=["Формулы суммы", "Формулы двойного угла"],
                ),
            ],
            exam_blueprint=ExamBlueprint(
                duration_min=45,
                total_points=3,
                section_a_count=1,
                section_a_points_each=1,
                section_b_tasks=[
                    ExamBlueprintTask(task_num=2, chapter_num=2, topic="Преобразования", points=2)
                ],
            ),
        )

        chapters = [
            ChapterContentSchema(
                chapter_num=1,
                title="Тригонометрические функции",
                learning_goal="Определение функций числового аргумента",
                definitions=[
                    DefinitionItem(
                        term="Синус угла",
                        definition=r"Ордината точки на единичной окружности: $y = \sin\alpha$.",
                    ),
                    DefinitionItem(
                        term="Косинус угла",
                        definition=r"Абсцисса точки на единичной окружности: $x = \cos\alpha$.",
                    ),
                ],
                theory_sections=[
                    TheorySection(
                        subheading="1.1 Единичная тригонометрическая окружность",
                        explanation=r"На окружности радиуса $R=1$ координаты точки задаются формулой $(\cos\alpha, \sin\alpha)$.",
                        formulas=[
                            TheoryFormula(
                                name="Основное тождество",
                                latex=r"\sin^2\alpha + \cos^2\alpha = 1",
                                meaning="Связывает синус и косинус одного аргумента",
                            ),
                            TheoryFormula(
                                name="Определение тангенса",
                                latex=r"\tan\alpha = \frac{\sin\alpha}{\cos\alpha}",
                                meaning=r"\cos\alpha \neq 0",
                            ),
                        ],
                    )
                ],
                remember_box=[r"Область значений синуса и косинуса: $[-1; 1]$."],
                common_traps=[
                    CommonTrapItem(
                        mistake=r"\sin(\alpha+\beta) = \sin\alpha + \sin\beta",
                        correction=r"Синус суммы: \sin\alpha\cos\beta + \cos\alpha\sin\beta",
                    )
                ],
                worked_examples=[
                    WorkedExampleItem(
                        title="Вычисление значения функции",
                        points=2,
                        problem=r"Найдите значение $\cos 150^\circ$.",
                        steps=[
                            SolutionStepItem(
                                action="Разложим аргумент через смежный угол",
                                math=r"\cos(180^\circ - 30^\circ) = -\cos 30^\circ",
                                point_award=1,
                            ),
                            SolutionStepItem(
                                action="Подставим табличное значение",
                                math=r"-\frac{\sqrt{3}}{2}",
                                point_award=1,
                            ),
                        ],
                        final_answer=r"-\frac{\sqrt{3}}{2}",
                    )
                ],
                self_check=[
                    SelfCheckItem(
                        id="1.1",
                        question=r"Чему равен $\tan 45^\circ$?",
                        hint="Табличный угол",
                        answer="1",
                    ),
                ],
                glossary_terms=[
                    {"kz": "Синус", "ru": "Синус", "en": "Sine"},
                    {"kz": "Косинус", "ru": "Косинус", "en": "Cosine"},
                ],
            ),
            ChapterContentSchema(
                chapter_num=2,
                title="Формулы сложения и приведения",
                learning_goal="Преобразование тригонометрических выражений",
                definitions=[
                    DefinitionItem(
                        term="Формулы приведения",
                        definition="Правила упрощения тригонометрических функций углов вида $\\frac{\\pi k}{2} \\pm \\alpha$.",
                    ),
                ],
                theory_sections=[
                    TheorySection(
                        subheading="2.1 Синус и косинус суммы и разности",
                        explanation=r"Формулы сложения позволяют находить точные значения функций нестандартных углов, например $75^\circ = 45^\circ + 30^\circ$.",
                        formulas=[
                            TheoryFormula(
                                name="Синус суммы",
                                latex=r"\sin(\alpha + \beta) = \sin\alpha\cos\beta + \cos\alpha\sin\beta",
                                meaning="Для любых вещественных углов",
                            ),
                            TheoryFormula(
                                name="Косинус суммы",
                                latex=r"\cos(\alpha + \beta) = \cos\alpha\cos\beta - \sin\alpha\sin\beta",
                                meaning="Знак меняется на противоположный",
                            ),
                        ],
                    )
                ],
                remember_box=[r"При переходе через $\frac{\pi}{2}$ функция меняется на кофункцию."],
                common_traps=[
                    CommonTrapItem(
                        mistake=r"Забывание смены знака в косинусе суммы",
                        correction=r"\cos(\alpha+\beta) содержит знак минус!",
                    )
                ],
                worked_examples=[
                    WorkedExampleItem(
                        title="Вычисление нестандартного угла",
                        points=2,
                        problem=r"Вычислите $\sin 75^\circ$.",
                        steps=[
                            SolutionStepItem(
                                action="Представим аргумент как сумму табличных углов",
                                math=r"\sin(45^\circ + 30^\circ) = \sin 45^\circ\cos 30^\circ + \cos 45^\circ\sin 30^\circ",
                                point_award=1,
                            ),
                            SolutionStepItem(
                                action="Подставим табличные значения и приведем подобные",
                                math=r"\frac{\sqrt{2}}{2}\cdot\frac{\sqrt{3}}{2} + \frac{\sqrt{2}}{2}\cdot\frac{1}{2} = \frac{\sqrt{6} + \sqrt{2}}{4}",
                                point_award=1,
                            ),
                        ],
                        final_answer=r"\frac{\sqrt{6} + \sqrt{2}}{4}",
                    )
                ],
                self_check=[
                    SelfCheckItem(
                        id="2.1",
                        question=r"Упростите выражение $\cos(\pi - \alpha)$.",
                        hint="Вторая четверть",
                        answer=r"-\cos\alpha",
                    ),
                ],
                glossary_terms=[
                    {"kz": "Тангенс", "ru": "Тангенс", "en": "Tangent"},
                    {"kz": "Аргумент", "ru": "Аргумент", "en": "Argument"},
                ],
            ),
        ]

        auditor_res = ExamAuditorSchema(
            exam=ExamVariantData(
                duration_min=45,
                total_points=3,
                section_a=[
                    ExamMCQItem(
                        num=1,
                        goal_code="10.2.1.1",
                        question=r"Чему равен $\cos 60^\circ$?",
                        options={
                            "A": r"$\frac{1}{2}$",
                            "B": r"$\frac{\sqrt{3}}{2}$",
                            "C": r"$\frac{\sqrt{2}}{2}$",
                            "D": "1",
                        },
                        points=1,
                        correct="A",
                        explanation="Табличное значение косинуса",
                    )
                ],
                section_b=[
                    ExamStructuredTaskItem(
                        num=2,
                        goal_code="10.2.1.2",
                        context=r"Упростите тригонометрическое выражение $\frac{\sin 2\alpha}{2\cos\alpha}$.",
                        subtasks=[
                            ExamSubtaskItem(
                                label="a)",
                                question="Примените формулу двойного угла и сократите дробь.",
                                points=2,
                                solution=r"\frac{2\sin\alpha\cos\alpha}{2\cos\alpha} = \sin\alpha",
                                descriptor="Верно разложил синус двойного угла (1 балл), выполнил сокращение (1 балл)",
                            )
                        ],
                    )
                ],
            ),
            corrected_formula_sheet=[
                {
                    "section": "1. Основные тождества",
                    "items": [
                        {
                            "name": "Основное тригонометрическое тождество",
                            "latex": r"\sin^2\alpha + \cos^2\alpha = 1",
                        },
                        {
                            "name": "Тангенс через синус и косинус",
                            "latex": r"\tan\alpha = \frac{\sin\alpha}{\cos\alpha}",
                        },
                    ],
                },
                {
                    "section": "2. Формулы сложения",
                    "items": [
                        {
                            "name": "Синус суммы",
                            "latex": r"\sin(\alpha+\beta) = \sin\alpha\cos\beta + \cos\alpha\sin\beta",
                        },
                        {
                            "name": "Косинус суммы",
                            "latex": r"\cos(\alpha+\beta) = \cos\alpha\cos\beta - \sin\alpha\sin\beta",
                        },
                    ],
                },
            ],
            corrected_glossary=[
                {"kz": "Синус", "ru": "Синус", "en": "Sine"},
                {"kz": "Косинус", "ru": "Косинус", "en": "Cosine"},
                {"kz": "Тангенс", "ru": "Тангенс", "en": "Tangent"},
                {"kz": "Котангенс", "ru": "Котангенс", "en": "Cotangent"},
                {"kz": "Бұрыш", "ru": "Угол", "en": "Angle"},
                {"kz": "Радиан", "ru": "Радиан", "en": "Radian"},
                {"kz": "Период", "ru": "Период", "en": "Period"},
                {"kz": "Амплитуда", "ru": "Амплитуда", "en": "Amplitude"},
                {"kz": "Анықталу облысы", "ru": "Область определения", "en": "Domain"},
                {"kz": "Мәндер жиыны", "ru": "Множество значений", "en": "Range"},
                {"kz": "Формула", "ru": "Формула", "en": "Formula"},
                {"kz": "Теңдеу", "ru": "Уравнение", "en": "Equation"},
            ],
        )

        assembled = validate_and_reconcile_handbook(plan, chapters, auditor_res, language="ru")

        # Generate cover overview image
        from app.academic_plotter import (
            generate_cover_overview_image,
            plot_trigonometric_waves,
            plot_unit_circle,
        )

        cover_img = generate_cover_overview_image("Математика", "Тригонометрия", lang="ru")
        chap1_img = plot_unit_circle(lang="ru")
        chap2_img = plot_trigonometric_waves(lang="ru")

        chapter_figures = {
            1: ("Единичная тригонометрическая окружность и проекции", chap1_img),
            2: ("Графики функций sin x и cos x на периоде", chap2_img),
        }

        # Render PDF via Playwright
        pdf_bytes = await render_handbook_pdf_playwright(
            assembled,
            cover_image_bytes=cover_img,
            chapter_figures_bytes=chapter_figures,
            language="ru",
        )

        self.assertGreater(len(pdf_bytes), 10000)

        # Audit PDF with pypdf
        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
        total_pages = len(reader.pages)
        self.assertGreaterEqual(total_pages, 5)

        full_text = ""
        for p in reader.pages:
            full_text += p.extract_text() + "\n"

        # Check absence of raw LaTeX delimiters in visible text
        self.assertNotIn(r"\(", full_text, "Found raw \\( in rendered PDF text!")
        self.assertNotIn(r"\)", full_text, "Found raw \\) in rendered PDF text!")
        self.assertNotIn(r"\[", full_text, "Found raw \\[ in rendered PDF text!")
        self.assertNotIn(r"\]", full_text, "Found raw \\] in rendered PDF text!")
        self.assertNotIn(r"\frac{", full_text, "Found raw \\frac{ in rendered PDF text!")
        self.assertNotIn(r"\sqrt{", full_text, "Found raw \\sqrt{ in rendered PDF text!")

        # Check absence of leaked physics boilerplate in math handbook
        self.assertNotIn(
            "систему СИ", full_text, "Found leaked 'систему СИ' in mathematics handbook!"
        )
        self.assertNotIn(
            "физический смысл",
            full_text,
            "Found leaked 'физический смысл' in mathematics handbook!",
        )
        self.assertNotIn(
            "Wikimedia", full_text, "Found fake 'Wikimedia' source under matplotlib plot!"
        )
        self.assertNotIn(
            "Вычисления по шагу",
            full_text,
            "Found placeholder 'Вычисления по шагу' in worked examples!",
        )

        # Check arithmetic and scores
        self.assertIn("3 балла", full_text, "Exam total marks should be 3 балла")

        # Check figures have honest source
        self.assertIn("Построено расчётным методом (Python / Matplotlib)", full_text)

    def test_deterministic_exam_synthesis(self):
        """Verifies fallback deterministic exam synthesis produces a valid, balanced exam."""
        blueprint = {"duration_min": 40, "total_points": 25}
        chap = ChapterContentSchema(
            chapter_num=1,
            title="Тригонометрические функции",
            learning_goal="Определение функций",
            definitions=[
                DefinitionItem(
                    term="Синус", definition="Отношение противолежащего катета к гипотенузе"
                )
            ],
            theory_sections=[
                TheorySection(
                    subheading="1.1 Определение",
                    explanation="Теория синуса",
                    derivation=None,
                    formulas=[
                        TheoryFormula(
                            name="Основное тождество",
                            latex=r"\sin^2\alpha + \cos^2\alpha = 1",
                            meaning="Для всех углов",
                        )
                    ],
                )
            ],
            remember_box=["Помни знаки четвертей"],
            common_traps=[
                CommonTrapItem(mistake="Знак во 2 четверти", correction="Синус положителен")
            ],
            worked_examples=[
                WorkedExampleItem(
                    title="Вычисление синуса",
                    points=3,
                    problem="Дано $\\cos\\alpha = 0.6$. Найдите $\\sin\\alpha$.",
                    steps=[
                        SolutionStepItem(
                            action="Применим формулу",
                            math=r"\sin^2\alpha = 1 - 0.36 = 0.64",
                            point_award=2,
                        )
                    ],
                    final_answer=r"\sin\alpha = 0.8",
                )
            ],
            self_check=[
                SelfCheckItem(
                    id="1.1",
                    question="Чему равен $\\sin 90^\\circ$?",
                    hint="Единичная окружность",
                    answer="1",
                )
            ],
            glossary_terms=[{"kz": "Синус", "ru": "Синус", "en": "Sine"}],
        )

        res = _synthesize_deterministic_exam(blueprint, [chap], "Математика", 10, "ru")
        self.assertIsInstance(res, ExamAuditorSchema)
        self.assertEqual(len(res.exam.section_a), 1)
        self.assertEqual(res.exam.section_a[0].points, 1)
        corr_key = res.exam.section_a[0].correct
        self.assertIn(corr_key, ["A", "B", "C", "D"])
        self.assertIn("1", res.exam.section_a[0].options[corr_key])
        self.assertEqual(len(res.exam.section_b), 3)

    def test_math_verifier_and_trig_notation(self):
        """Verifies SymPy identity checking and RK/NIS trig notation normalization."""
        from app.math_verifier import (
            normalize_trig_notation,
            verify_and_fix_deg_rad_table,
            verify_and_fix_quadrant_table,
            verify_identity_numerically,
        )

        # 1. Notation normalization: tan -> tg, cot -> ctg
        raw_eq = r"\tan^2\alpha + 1 = \cot\beta"
        norm_eq = normalize_trig_notation(raw_eq)
        self.assertIn(r"\operatorname{tg}", norm_eq)
        self.assertIn(r"\operatorname{ctg}", norm_eq)
        self.assertNotIn(r"\tan", norm_eq)
        self.assertNotIn(r"\cot", norm_eq)

        # 2. SymPy identity checking
        valid_id = r"\sin^2\alpha + \cos^2\alpha = 1"
        is_ok, reason = verify_identity_numerically(valid_id)
        self.assertTrue(is_ok, reason)

        # Invalid identity
        invalid_id = r"\sin^2\alpha - \cos^2\alpha = 1"
        is_ok_inv, _ = verify_identity_numerically(invalid_id)
        self.assertFalse(is_ok_inv)

        # 3. Quadrant signs repair
        bad_quad = {"title": "Знаки функций", "headers": [], "rows": []}
        fixed_quad = verify_and_fix_quadrant_table(bad_quad)
        self.assertEqual(len(fixed_quad["rows"]), 4)
        self.assertEqual(fixed_quad["rows"][0][0], "I")

        # 4. Deg-Rad table completion
        empty_tbl = {"title": "Таблица градусов и радианов", "headers": [], "rows": []}
        fixed_deg = verify_and_fix_deg_rad_table(empty_tbl)
        self.assertTrue(len(fixed_deg["rows"]) >= 10)

    def test_visual_linter_and_auto_fix(self):
        """Verifies AST and regex linter detects raw LaTeX and auto-fixes common blunders."""
        from app.visual_linter import auto_fix_matplotlib_code, lint_matplotlib_code

        # Bad code with raw frac and unescaped \pi
        bad_code = """
import matplotlib.pyplot as plt
plt.title("frac{pi}{4}")
plt.savefig("test.png")
"""
        fixed = auto_fix_matplotlib_code(bad_code, language="ru")
        self.assertIn(r'r"$\frac{\pi}{4}$"', fixed)
        self.assertIn("bbox_inches", fixed)

        # Linter detects Kazakh in Russian doc
        kz_code = 'plt.title("Бірлік шеңбер")'
        is_clean, issues = lint_matplotlib_code(kz_code, language="ru")
        self.assertFalse(is_clean)
        self.assertTrue(any("Kazakh" in iss for iss in issues))

    def test_mcq_option_shuffling(self):
        """Verifies deterministic shuffling evenly distributes correct answers without losing answer data."""
        from app.handbook_pipeline import _shuffle_mcq_options

        item = ExamMCQItem(
            num=1,
            goal_code="10.1",
            question="Чему равен $\\cos 0$?",
            options={"A": "1", "B": "0", "C": "-1", "D": "2"},
            points=1,
            correct="A",
            explanation="cos(0) = 1",
        )
        shuffled = _shuffle_mcq_options(item)
        corr_letter = shuffled.correct
        # Correct answer must still point to "1"
        self.assertEqual(shuffled.options[corr_letter], "1")
        self.assertEqual(len(shuffled.options), 4)

    def test_formula_and_glossary_backfill(self):
        """Verifies that empty auditor formula sheet and glossary are backfilled from chapters."""
        plan = HandbookPlanSchema(
            title="Математика 10: Тригонометрия",
            subtitle="Полный курс",
            study_tips=["Совет 1"],
            spec_map=[],
            chapters=[
                ChapterPlanItem(
                    chapter_num=1,
                    title="Функции",
                    goal="Цель",
                    subtopics=["Подтема 1"],
                    planned_visuals=[],
                )
            ],
            exam_blueprint=ExamBlueprint(
                duration_min=40,
                total_points=5,
                section_a_count=1,
                section_a_points_each=1,
                section_b_tasks=[],
            ),
        )

        chap = ChapterContentSchema(
            chapter_num=1,
            title="Функции",
            learning_goal="Цель",
            definitions=[],
            theory_sections=[
                TheorySection(
                    subheading="1.1 Свойства",
                    explanation="Объяснение",
                    derivation=None,
                    formulas=[
                        TheoryFormula(
                            name="Формула приведения",
                            latex=r"\sin(\pi-\alpha)=\sin\alpha",
                            meaning="Угол",
                        )
                    ],
                )
            ],
            remember_box=[],
            common_traps=[],
            worked_examples=[],
            self_check=[],
            glossary_terms=[{"kz": "Бұрыш", "ru": "Угол", "en": "Angle"}],
        )

        empty_auditor = ExamAuditorSchema(
            exam=ExamVariantData(
                duration_min=40,
                total_points=1,
                section_a=[
                    ExamMCQItem(
                        num=1,
                        goal_code="10.1",
                        question="Тест",
                        options={"A": "1", "B": "2", "C": "3", "D": "4"},
                        points=1,
                        correct="A",
                        explanation="",
                    )
                ],
                section_b=[],
            ),
            corrected_formula_sheet=[],
            corrected_glossary=[],
            qa_flags=[],
        )

        assembled = validate_and_reconcile_handbook(
            plan, [chap], empty_auditor, language="ru", subject="Математика"
        )
        # Formula sheet backfilled
        self.assertTrue(len(assembled["formula_sheet"]) > 0)
        self.assertEqual(assembled["formula_sheet"][0]["items"][0]["name"], "Формула приведения")
        # Glossary backfilled
        self.assertTrue(len(assembled["glossary"]) > 0)
        self.assertEqual(assembled["glossary"][0]["ru"], "Угол")

    def test_neq_latex_preservation(self):
        text = r"При условии \cos x \neq 0 и \sin x \neq 0 получаем решение."
        res = normalize_latex_for_katex(text)
        self.assertNotIn("<br/>eq", res)
        self.assertNotIn("eq0", res)
        self.assertIn(r"\neq", res)

    def test_deterministic_spec_map_keys_and_points(self):
        plan = HandbookPlanSchema(
            title="Математика 10: Тригонометрия",
            subtitle="Полный курс",
            study_tips=["Учите формулы"],
            spec_map=[],
            chapters=[
                ChapterPlanItem(
                    chapter_num=1,
                    title="Радианная мера",
                    goal="10.1.1.1",
                    subtopics=["Углы"],
                    required_tables=[],
                    planned_visuals=[],
                    example_types=[],
                ),
                ChapterPlanItem(
                    chapter_num=2,
                    title="Функции",
                    goal="10.1.1.2",
                    subtopics=["Синус"],
                    required_tables=[],
                    planned_visuals=[],
                    example_types=[],
                ),
            ],
            exam_blueprint=ExamBlueprint(
                duration_min=40,
                total_points=5,
                section_a_count=2,
                section_a_points_each=1,
                section_b_tasks=[
                    ExamBlueprintTask(task_num=3, chapter_num=1, topic="Углы", points=3)
                ],
            ),
        )
        chaps = [
            ChapterContentSchema(
                chapter_num=1,
                title="Радианная мера",
                learning_goal="10.1.1.1",
                definitions=[DefinitionItem(term="Угол", definition="Мера")],
                theory_sections=[
                    TheorySection(subheading="1.1", explanation="Теория", formulas=[], tables=[])
                ],
                remember_box=["Правило"],
                common_traps=[CommonTrapItem(mistake="М", correction="П")],
                worked_examples=[
                    WorkedExampleItem(
                        title="П1",
                        points=1,
                        problem="Условие",
                        steps=[SolutionStepItem(action="А", math="М", point_award=1)],
                        final_answer="1",
                    )
                ],
                self_check=[SelfCheckItem(id="1.1", question="В", hint="П", answer="1")],
                glossary_terms=[{"kz": "Бұрыш", "ru": "Угол", "en": "Angle"}],
            ),
            ChapterContentSchema(
                chapter_num=2,
                title="Функции",
                learning_goal="10.1.1.2",
                definitions=[DefinitionItem(term="Синус", definition="Отношение")],
                theory_sections=[
                    TheorySection(subheading="2.1", explanation="Теория", formulas=[], tables=[])
                ],
                remember_box=["Правило"],
                common_traps=[CommonTrapItem(mistake="М", correction="П")],
                worked_examples=[
                    WorkedExampleItem(
                        title="П2",
                        points=1,
                        problem="Условие",
                        steps=[SolutionStepItem(action="А", math="М", point_award=1)],
                        final_answer="1",
                    )
                ],
                self_check=[SelfCheckItem(id="2.1", question="В", hint="П", answer="1")],
                glossary_terms=[{"kz": "Синус", "ru": "Синус", "en": "Sine"}],
            ),
        ]
        auditor = ExamAuditorSchema(
            exam=ExamVariantData(
                duration_min=40,
                total_points=5,
                section_a=[
                    ExamMCQItem(
                        num=1,
                        goal_code="10.1.1.1",
                        question="В1",
                        options={"A": "1", "B": "2", "C": "3", "D": "4"},
                        points=1,
                        correct="A",
                        explanation="",
                    ),
                    ExamMCQItem(
                        num=2,
                        goal_code="10.1.1.2",
                        question="В2",
                        options={"A": "1", "B": "2", "C": "3", "D": "4"},
                        points=1,
                        correct="B",
                        explanation="",
                    ),
                ],
                section_b=[
                    ExamStructuredTaskItem(
                        num=3,
                        goal_code="10.1.1.1",
                        context="Контекст",
                        subtasks=[
                            ExamSubtaskItem(
                                label="a)",
                                question="В",
                                points=1,
                                descriptor="Д",
                                solution="С",
                            ),
                            ExamSubtaskItem(
                                label="b)",
                                question="В",
                                points=2,
                                descriptor="Д",
                                solution="С",
                            ),
                        ],
                    )
                ],
            ),
            corrected_formula_sheet=[],
            corrected_glossary=[],
            qa_flags=[],
        )

        assembled = validate_and_reconcile_handbook(
            plan, chaps, auditor, language="ru", subject="Математика"
        )
        spec_map = assembled["spec_map"]
        self.assertEqual(len(spec_map), 2)
        total_spec_pts = sum(row["points"] for row in spec_map)
        self.assertEqual(total_spec_pts, assembled["exam"]["total_points"])
        for row in spec_map:
            self.assertTrue(len(row["goal_code"]) > 0)
            self.assertTrue(len(row["skill"]) > 0)
            self.assertGreater(row["points"], 0)
            self.assertIn("№", row["task_numbers"])

    def test_archetype_plot_generators(self):
        from app.academic_plotter import get_fallback_plot_by_archetype

        cap1, b1 = get_fallback_plot_by_archetype("tan_cot")
        self.assertIn("асимптот", cap1.lower())
        self.assertGreater(len(b1), 5000)

        cap2, b2 = get_fallback_plot_by_archetype("inverse_trig")
        self.assertIn("обратных", cap2.lower())
        self.assertGreater(len(b2), 5000)

        # Biological archetypes
        cap3, b3 = get_fallback_plot_by_archetype("action_potential")
        self.assertIn("потенциал", cap3.lower())
        self.assertGreater(len(b3), 5000)

        cap4, b4 = get_fallback_plot_by_archetype("conduction_velocity")
        self.assertIn("скорост", cap4.lower())
        self.assertGreater(len(b4), 5000)

    def test_subject_profile_detection(self):
        """Verifies automatic detection of subject profiles."""
        from app.handbook_schema import SubjectProfile, detect_subject_profile

        self.assertEqual(
            detect_subject_profile("Нейронные связи", "Биология"),
            SubjectProfile.NATURAL_SCIENCE,
        )
        self.assertEqual(
            detect_subject_profile("Тригонометрия", "Математика"),
            SubjectProfile.QUANTITATIVE,
        )
        self.assertEqual(
            detect_subject_profile("Законы Ньютона", "Физика"),
            SubjectProfile.QUANTITATIVE,
        )
        self.assertEqual(
            detect_subject_profile("Казахское ханство", "История Казахстана"),
            SubjectProfile.HUMANITIES,
        )

    def test_biology_natural_science_assembly_and_structures_sheet(self):
        """Verifies that natural science handbooks build structures_sheet and never leak math into Section B."""
        from app.handbook_schema import (
            ChapterContentSchema,
            ChapterPlanItem,
            DefinitionItem,
            HandbookPlanSchema,
            SelfCheckItem,
            TheorySection,
        )

        plan = HandbookPlanSchema(
            title="Биология 10: Нейронные связи",
            subtitle="Физиология нервной системы",
            subject_profile="natural_science",
            short_slug="biologiya_10_neyronnye_svyazi",
            study_tips=["Анализируйте взаимосвязь строения и функции"],
            spec_map=[],
            chapters=[
                ChapterPlanItem(
                    chapter_num=1,
                    title="Строение нейрона",
                    goal="10.1.1.1",
                    subtopics=["Строение"],
                    required_tables=["Сравнительная таблица"],
                    planned_visuals=[],
                    example_types=[],
                )
            ],
            exam_blueprint=ExamBlueprint(
                duration_min=40,
                total_points=25,
                section_a_count=5,
                section_a_points_each=1,
                section_b_tasks=[],
            ),
        )

        chap = ChapterContentSchema(
            chapter_num=1,
            title="Строение нейрона",
            learning_goal="Описать строение нейрона",
            definitions=[
                DefinitionItem(term="Аксон", definition="Длинный отросток нейрона"),
                DefinitionItem(term="Дендриты", definition="Короткие ветвящиеся отростки"),
            ],
            theory_sections=[
                TheorySection(
                    subheading="1.1 Части нейрона",
                    explanation="Нейрон состоит из тела, дендритов и аксона.",
                    formulas=[],
                    tables=[
                        {
                            "title": "Сравнение аксона и дендритов",
                            "headers": ["Параметр", "Аксон", "Дендриты"],
                            "rows": [["Количество", "Один", "Множество"]],
                        }
                    ],
                )
            ],
            remember_box=["Строение определяет функцию проведения импульса"],
            common_traps=[],
            worked_examples=[],
            self_check=[
                SelfCheckItem(
                    id="1.1",
                    question="Какова функция миелиновой оболочки?",
                    hint="Изоляция",
                    answer="Электрическая изоляция и ускорение проведения импульса",
                )
            ],
            glossary_terms=[
                {"kz": "Нейрон", "ru": "Нейрон", "en": "Neuron"},
            ],
        )

        # Synthesize fallback exam for biology
        exam_res = _synthesize_deterministic_exam(
            plan.exam_blueprint.model_dump(),
            [chap],
            subject="Биология",
            grade=10,
            language="ru",
            subject_profile="natural_science",
        )

        # Check Section B tasks do NOT contain math formulas
        for t in exam_res.exam.section_b:
            self.assertNotIn("Упростите выражение", t.subtasks[0].question)
            self.assertNotIn(r"\sin", t.subtasks[0].solution)
            self.assertIn("структур", t.subtasks[0].question.lower())

        assembled = validate_and_reconcile_handbook(
            plan,
            [chap],
            exam_res,
            language="ru",
            subject="Биология",
            grade=10,
            subject_profile="natural_science",
        )

        # For natural science: formula_sheet must be empty, structures_sheet must be present
        self.assertEqual(len(assembled["formula_sheet"]), 0)
        self.assertGreater(len(assembled["structures_sheet"]), 0)
        self.assertEqual(assembled["structures_sheet"][0]["type"], "table")
        self.assertIn("Сравнение аксона и дендритов", assembled["structures_sheet"][0]["section"])

    def test_all_prompts_formatting_safety(self):
        """Verifies that all prompt templates format cleanly without KeyError on missing fields."""
        from app.intent_director import detect_fallback_blueprint
        from app.prompts import (
            ARCHITECT_PROMPT,
            CHAPTER_WRITER_PROMPT,
            EXAM_SECTION_A_PROMPT,
            EXAM_SECTION_B_PROMPT,
            ONE_PAGE_SYNTHESIS_PROMPT,
            VISUAL_CODER_PROMPT,
        )

        bp = detect_fallback_blueprint("Атмосфера Казахстана", "География", 10, "ru")

        # 1. ARCHITECT_PROMPT with blueprint
        formatted_arch = ARCHITECT_PROMPT.format(
            topic="Атмосфера Казахстана",
            subject="География",
            grade=10,
            language="русский",
            domain_family=bp.domain_family,
            document_mode=bp.document_mode,
            total_points=bp.total_points,
            section_modules_summary="Режим: exam_textbook",
            short_slug=bp.suggested_slug,
        )
        self.assertIn("География", formatted_arch)
        self.assertIn("Атмосфера Казахстана", formatted_arch)

        # 2. CHAPTER_WRITER_PROMPT
        formatted_chap = CHAPTER_WRITER_PROMPT.format(
            subject="География",
            grade=10,
            chapter_num=1,
            chapter_title="Строение атмосферы",
            language="русский",
            chapter_json="{}",
            teacher_context="Отсутствует",
            covered_memory_summary="Отсутствует",
            domain_family="earth_life_science",
            example_style="worked_examples",
        )
        self.assertIn("География", formatted_chap)

        # 3. VISUAL_CODER_PROMPT
        formatted_vis = VISUAL_CODER_PROMPT.format(
            output_path="/tmp/test.png",
            visual_description="График изменения температуры",
            language="русский",
            subject="География",
        )
        self.assertIn("География", formatted_vis)

        # 4. EXAM_SECTION_A_PROMPT
        formatted_a = EXAM_SECTION_A_PROMPT.format(
            topic="Атмосфера",
            subject="География",
            grade=10,
            language="русский",
            target_count=8,
            used_examples_summary="",
        )
        self.assertIn("География", formatted_a)

        # 5. EXAM_SECTION_B_PROMPT
        formatted_b = EXAM_SECTION_B_PROMPT.format(
            topic="Атмосфера",
            subject="География",
            grade=10,
            language="русский",
            section_b_points=22,
            used_examples_summary="",
            num_tasks=4,
            start_task_num=9,
            end_task_num=12,
        )
        self.assertIn("22", formatted_b)

        # 6. ONE_PAGE_SYNTHESIS_PROMPT
        formatted_syn = ONE_PAGE_SYNTHESIS_PROMPT.format(
            topic="Атмосфера",
            subject="География",
            grade=10,
            language="русский",
        )
        self.assertIn("География", formatted_syn)

    async def test_run_architect_stage_formatting_execution(self):
        """Verifies run_architect_stage formats prompt without KeyError with and without blueprint."""
        from unittest.mock import patch

        from app.handbook_pipeline import run_architect_stage
        from app.intent_director import detect_fallback_blueprint

        dummy_plan = HandbookPlanSchema(
            title="Тестовый план",
            subtitle="Подзаголовок",
            subject_profile="earth_life_science",
            short_slug="geografiya_10_test",
            study_tips=["Совет 1"],
            spec_map=[],
            chapters=[],
            exam_blueprint=ExamBlueprint(
                duration_min=40,
                total_points=30,
                section_a_count=8,
                section_a_points_each=1,
                section_b_tasks=[],
            ),
        )

        with patch("app.handbook_pipeline._retry_chat_structured", return_value=dummy_plan):
            # Test with blueprint
            bp = detect_fallback_blueprint("Атмосфера Казахстана", "География", 10, "ru")
            plan1 = await run_architect_stage(
                topic="Атмосфера Казахстана",
                subject="География",
                grade=10,
                language="ru",
                blueprint=bp,
            )
            self.assertEqual(plan1.short_slug, "geografiya_10_test")

            # Test without blueprint
            plan2 = await run_architect_stage(
                topic="Атмосфера Казахстана",
                subject="География",
                grade=10,
                language="ru",
                blueprint=None,
            )
            self.assertEqual(plan2.short_slug, "geografiya_10_test")


if __name__ == "__main__":
    unittest.main()
