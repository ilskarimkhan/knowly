"""app/handbook_schema.py - Schema for Publishing-Grade Study Guides and Exam Handbooks.

Designed according to NIS/BIL, Kazakhstan national curriculum (Оқулық / ТЖБ / СОЧ),
and Cambridge Assessment International Education (CAIE) standards.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class SubjectCategory(str, Enum):
    PHYSICS = "Физика"
    MATHEMATICS = "Математика"
    BIOLOGY = "Биология"
    CHEMISTRY = "Химия"
    HISTORY = "История"
    INFORMATICS = "Информатика"
    GEOGRAPHY = "География"
    PSYCHOLOGY = "Психология"
    GENERAL = "Общее"


class HandbookTier(str, Enum):
    """Adaptive depth tier of study guide or handbook."""

    EXPRESS = "express"  # 4-8 pages (quick revision, single topic)
    COMPREHENSIVE = "comprehensive"  # 8-16 pages (standard оқулық, ТЖБ/СОЧ)
    MASTER_BOOK = "master_book"  # 20-40+ pages (complete course / МЭСК master book)


class CalloutColor(str, Enum):
    BLUE = "blue"  # Анықтама / Определение / Concept
    PURPLE = "purple"  # Есте сақта! / Запомни! / Core Law
    RED = "red"  # Жиі қате / Ловушка / Critical Warning
    GREEN = "green"  # Мысал / Шешуі / Worked Solution with marks
    SLATE = "slate"  # Өзіңді тексер / Тест / Self-Check


# ---------------------------------------------------------------------------
# Метаданные и Спецификация экзамена
# ---------------------------------------------------------------------------


class ExamSpecItem(BaseModel):
    """Строка карты спецификации экзамена (ТЖБ/СОЧ спецификациясы)."""

    objective_code: str = Field(..., description="Код цели обучения (напр. '10.1.1.2')")
    description_kz: str = Field(..., description="Мақсат сипаттамасы (қазақша)")
    description_ru: str = Field("", description="Описание цели обучения (русский)")
    cognitive_level: str = Field(
        "Қолдану",
        description="Ойлау дағдыларының деңгейі: Білу және түсіну / Қолдану / Жоғары деңгей дағдылары",
    )
    question_ref: str = Field(..., description="Тапсырма нөмірі (напр. '№1', '№5 (a, b)')")
    section_ref: str = Field(..., description="Пособиедегі тиісті бөлім (напр. 'Бөлім 1.2')")
    max_points: int = Field(1, description="Бөлінген максималды балл")


class HandbookMetadata(BaseModel):
    """Метаданные пособия для титульного листа и колонтитулов."""

    title: str = Field(
        ..., description="Басты атауы (напр. 'Физика 10 · 1-тоқсан · ТЖБ-ға дайындық')"
    )
    subtitle: str = Field(
        "", description="Қосымша атауы (напр. 'Қорытынды бақылауға арналған толық суперконспект')"
    )
    subject: SubjectCategory = Field(SubjectCategory.PHYSICS, description="Пән / Предмет")
    grade: int = Field(10, description="Сынып / Класс (7-12)")
    term: int | None = Field(1, description="Тоқсан / Четверть (1, 2, 3, 4)")
    exam_type: str = Field(
        "ТЖБ (СОЧ)", description="Емтихан түрі: ТЖБ (СОЧ), БЖБ (СОР), ҰБТ (ЕНТ), Атлас"
    )
    academic_year: str = Field("2026-2027", description="Оқу жылы")
    author_organization: str = Field(
        "Knowly Academic Board & Methodological Council", description="Баспагер / Автор"
    )
    curriculum_standard: str = Field(
        "ҚР Оқу-ағарту министрлігінің мемлекеттік стандарты (НЗМ / БИЛ бейіні)",
        description="Бағдарлама стандарты",
    )
    target_tags: list[str] = Field(default_factory=list, description="Ключевые предметные теги")
    language: str = Field("kz", description="Негізгі тіл ('kz', 'ru', 'en', 'multilingual')")
    tier: HandbookTier = Field(
        HandbookTier.COMPREHENSIVE,
        description="Пособие көлемі мен деңгейі (express / comprehensive / master_book)",
    )
    estimated_pages: int = Field(32, description="Жоспарланған беттер саны")


# ---------------------------------------------------------------------------
# Формулы, Графика и Примеры
# ---------------------------------------------------------------------------


class FormulaVariable(BaseModel):
    symbol: str = Field(..., description="Белгіленуі (напр. 'v_0', 'm')")
    name_kz: str = Field(..., description="Атауы қазақша (напр. 'бастапқы жылдамдық')")
    name_ru: str = Field("", description="Атауы орысша (напр. 'начальная скорость')")
    unit: str = Field(..., description="Өлшем бірлігі ХБЖ (напр. 'м/с', 'кг', 'Дж')")


class FormulaItem(BaseModel):
    name: str = Field(..., description="Формула атауы (напр. 'Жылдамдық теңдеуі')")
    latex: str = Field(..., description="LaTeX коды (напр. r'v(t) = v_0 + at')")
    explanation: str = Field("", description="Физикалық/математикалық мағынасы")
    variables: list[FormulaVariable] = Field(
        default_factory=list, description="Өлшем бірліктері мен айнымалылар"
    )
    derivation_note: str = Field("", description="Қорытып шығару немесе қолдану шекаралары")


class ScientificChartSpec(BaseModel):
    """Спецификация для автоматической генерации научного графика через Matplotlib."""

    chart_id: str = Field(..., description="Графиктің бірегей ID-і")
    chart_type: str = Field(
        ...,
        description="Тип графика: 'trajectory_2d', 'kinetics_curve', 'function_plot', 'phase_diagram', 'vector_field', 'timeline'",
    )
    title: str = Field(..., description="График тақырыбы")
    x_label: str = Field(..., description="X осі (напр. 'Уақыт, t (с)')")
    y_label: str = Field(..., description="Y осі (напр. 'Координата, x (м)')")
    parameters: dict[str, Any] = Field(
        default_factory=dict,
        description="Математические параметры (напр. v0=20, angle=45, Vmax=100, Km=5)",
    )
    caption: str = Field(..., description="Суреттің астындағы түсіндірме (Figure caption)")


class SolutionStep(BaseModel):
    step_number: int = Field(..., description="Қадам реті")
    description: str = Field(..., description="Қадам мәні және логикалық дәйек")
    formula_latex: str = Field("", description="Қолданылған математикалық өрнек")
    allocated_marks: int = Field(1, description="Осы қадам үшін қойылатын балл (напр. 1)")
    grading_descriptor: str = Field(
        ..., description="Бағалау критерийі/дескрипторы (напр. 'кинематика формуласын жазды')"
    )


class WorkedExample(BaseModel):
    """Разобранный типовой пример уровня ТЖБ/СОЧ с пошаговой схемой разбалловки."""

    example_id: str = Field(..., description="Мысал коды (напр. 'Ex 1.1')")
    title: str = Field(..., description="Тапсырма тақырыбы")
    difficulty: str = Field("Орташа", description="Деңгейі: Базалық / Орташа / Күрделі")
    problem_statement: str = Field(..., description="Есептің берілгені мен шарты (Дано)")
    chart_ref: str | None = Field(
        None, description="Байланысты график ID-і (ScientificChartSpec.chart_id)"
    )
    solution_steps: list[SolutionStep] = Field(
        default_factory=list, description="Қадамдық толық шешуі"
    )
    final_answer: str = Field(..., description="Түпкілікті жауабы (өлшем бірлігімен)")
    total_marks: int = Field(..., description="Жалпы балл сомасы")
    pitfall_warning: str = Field("", description="Осы типті есепте жиі жіберілетін қате")


class ExpressCheckQuestion(BaseModel):
    question: str = Field(..., description="Сұрақ")
    correct_answer: str = Field(..., description="Дұрыс жауап")
    hint: str = Field("", description="Нұсқаулық немесе формулаға сілтеме")


# ---------------------------------------------------------------------------
# Раздел пособия (HandbookSection)
# ---------------------------------------------------------------------------


class HandbookSection(BaseModel):
    section_number: str = Field(..., description="Бөлім реті (напр. '1.1')")
    objective_code: str = Field(..., description="Оқу мақсатының коды (напр. '10.1.1.2')")
    title: str = Field(..., description="Бөлім атауы")

    # 1. Анықтама (Синий коллаут)
    definitions: list[dict[str, str]] = Field(
        default_factory=list,
        description="Кілт сөздер мен анықтамалар: [{'term': '...', 'definition': '...'}]",
    )

    # 2. Негізгі теориялық бөлім
    theory_text_md: str = Field(..., description="Негізгі теориялық мәтін (Markdown)")

    # 3. Математикалық / Химиялық аппарат
    formulas: list[FormulaItem] = Field(default_factory=list, description="Формулалар блогы")

    # 4. Есте сақта! (Фиолетовый коллаут)
    key_laws_and_rules: list[str] = Field(
        default_factory=list, description="Негізгі заңдар мен ережелер"
    )

    # 5. Жиі қателер мен тұзақтар (Красный коллаут)
    pitfalls_and_traps: list[str] = Field(
        default_factory=list, description="Жиі кездесетін қателіктер"
    )

    # 6. Разобранные типовые примеры с баллами (Зеленый коллаут)
    worked_examples: list[WorkedExample] = Field(
        default_factory=list, description="Критерийлік шешімдері бар мысалдар"
    )

    # 7. Графиктер мен ғылыми сызбалар
    charts: list[ScientificChartSpec] = Field(
        default_factory=list, description="Бөлімнің ғылыми иллюстрациялары"
    )

    # 8. Өзіңді тексер (Экспресс-проверка)
    self_check_questions: list[ExpressCheckQuestion] = Field(
        default_factory=list, description="Бекіту сұрақтары"
    )


# ---------------------------------------------------------------------------
# Экзаменационный тренажер (ТЖБ / СОЧ Тренажеры)
# ---------------------------------------------------------------------------


class MultipleChoiceQuestion(BaseModel):
    number: int = Field(..., description="Тапсырма нөмірі")
    objective_code: str = Field(..., description="Байланысты оқу мақсаты")
    text: str = Field(..., description="Сұрақ мәтіні")
    options: dict[str, str] = Field(
        ..., description="Нұсқалар: {'A': '...', 'B': '...', 'C': '...', 'D': '...'}"
    )
    correct_option: str = Field(..., description="Дұрыс нұсқа кілті ('A'-'D')")
    explanation: str = Field("", description="Дұрыс жауаптың негіздемесі")
    mark: int = Field(1, description="Балл (әдетте 1)")


class SubQuestion(BaseModel):
    sub_label: str = Field(..., description="Бөлімше әрпі ('a)', 'b)', 'c)')")
    text: str = Field(..., description="Тапсырма шарты")
    allocated_marks: int = Field(1, description="Осы бөлімшеге тиесілі балл")
    criteria: list[str] = Field(
        default_factory=list, description="Дескрипторлар тізімі (1 балл бойынша)"
    )
    model_answer: str = Field(..., description="Эталонды шешімі")


class StructuredQuestion(BaseModel):
    number: int = Field(..., description="Тапсырма нөмірі")
    objective_code: str = Field(..., description="Байланысты оқу мақсаты")
    context_text: str = Field(
        ..., description="Мәнмәтін, бастапқы деректер немесе график сілтемесі"
    )
    chart_ref: str | None = Field(None, description="График ID-і")
    sub_questions: list[SubQuestion] = Field(..., description="Бөлімшелер (a, b, c)")
    total_marks: int = Field(..., description="Осы есептің жалпы балы")


class ExamSimulator(BaseModel):
    """Толық ТЖБ / СОЧ емтихандық нұсқасы спецификациясымен."""

    exam_title: str = Field(
        ..., description="Тренажер атауы (напр. '1-тоқсандық ТЖБ бақылау нұсқасы')"
    )
    duration_minutes: int = Field(80, description="Берілген уақыт (минутпен)")
    total_marks: int = Field(35, description="Жалпы балл саны")
    passing_score: int = Field(20, description="Өту балы")
    section_a_mcq: list[MultipleChoiceQuestion] = Field(
        default_factory=list, description="Секция А: Тест тапсырмалары"
    )
    section_b_structured: list[StructuredQuestion] = Field(
        default_factory=list, description="Секция В: Құрылымдалған есептер"
    )


# ---------------------------------------------------------------------------
# Сводные таблицы и словарь
# ---------------------------------------------------------------------------


class TrilingualTerm(BaseModel):
    kz: str = Field(..., description="Қазақша атауы")
    ru: str = Field(..., description="Орысша атауы")
    en: str = Field(..., description="Ағылшынша атауы")
    definition: str = Field("", description="Қысқаша түсініктемесі")


# ---------------------------------------------------------------------------
# Итоговая генеральная схема пособия (SuperHandbookSchema)
# ---------------------------------------------------------------------------


class SuperHandbookSchema(BaseModel):
    """Корневая модель полноценного суперконспекта и экзаменационного пособия."""

    metadata: HandbookMetadata
    study_guide_tips: list[str] = Field(
        default_factory=list,
        description="«Қалай оқу керек» бөліміндегі әдістемелік нұсқаулықтар",
    )
    exam_spec_map: list[ExamSpecItem] = Field(
        default_factory=list,
        description="ТЖБ/СОЧ Спецификация картасы",
    )
    sections: list[HandbookSection] = Field(
        default_factory=list,
        description="Пособиедегі негізгі тақырыптық бөлімдер",
    )
    exam_simulator: ExamSimulator | None = Field(
        None,
        description="Емтихандық тест және бақылау тапсырмалары",
    )
    formula_cheat_sheet: list[FormulaItem] = Field(
        default_factory=list,
        description="Жиынтық формулалар парағы (шпаргалка)",
    )
    trilingual_glossary: list[TrilingualTerm] = Field(
        default_factory=list,
        description="Үш тілді академиялық терминдер сөздігі (KZ / RU / EN)",
    )


# ---------------------------------------------------------------------------
# Компактная схема для легковесного AI-инференса (Groq / Cerebras Friendly)
# ---------------------------------------------------------------------------


class CompactHandbookSchema(BaseModel):
    """Легковесная схема (< 3KB JSON-schema) для генерации через LLM без 413 Payload Too Large."""

    title: str = Field(description="Тақырып атауы / Название темы")
    subject: str = Field(description="Пән / Предмет")
    tier: str = Field("comprehensive", description="Деңгейі: express / comprehensive / master_book")
    target_tags: list[str] = Field(default_factory=list, description="Кілт сөздер тегтері")
    study_tips: list[str] = Field(
        default_factory=list, description="Қалай оқу керек бойынша 2-3 нұсқаулық"
    )
    definitions: list[dict[str, str]] = Field(
        default_factory=list,
        description="Анықтамалар: [{'term': '...', 'definition': '...'}]",
    )
    theory_summary: str = Field("", description="Теориялық негізгі түсінік (2-3 абзац)")
    formulas: list[dict[str, str]] = Field(
        default_factory=list,
        description="Формулалар: [{'name': '...', 'latex': '...', 'explanation': '...'}]",
    )
    key_laws_and_rules: list[str] = Field(default_factory=list, description="Есте сақта қағидалары")
    pitfalls_and_traps: list[str] = Field(
        default_factory=list, description="Жиі жіберілетін қателіктер"
    )
    worked_problem_statement: str = Field("", description="Типтік есептің берілгені мен шарты")
    worked_steps: list[str] = Field(default_factory=list, description="Шешу қадамдары [1 балл]")
    worked_answer: str = Field("", description="Түпкілікті жауабы")
    quiz_questions: list[dict[str, str]] = Field(
        default_factory=list,
        description="Өзіңді тексер сұрақтары: [{'q': '...', 'a': '...', 'hint': '...'}]",
    )
    mcq_test: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Тест сұрағы: [{'text': '...', 'options': {'A': '...', 'B': '...'}, 'correct': 'A', 'explanation': '...'}]",
    )
    glossary_terms: list[dict[str, str]] = Field(
        default_factory=list,
        description="Сөздік: [{'kz': '...', 'ru': '...', 'en': '...'}]",
    )


def expand_compact_to_super_handbook(compact: CompactHandbookSchema) -> SuperHandbookSchema:
    """Expands compact LLM-generated data into a full, publishing-grade SuperHandbookSchema."""
    subj_cat = SubjectCategory.GENERAL
    for s_enum in SubjectCategory:
        if s_enum.value.lower() == compact.subject.lower():
            subj_cat = s_enum
            break

    tags = compact.target_tags or [f"#{compact.subject}", "#Оқулық", "#ТЖБ", "#Дайындық"]
    tips = compact.study_tips or [
        "Әр бөлім: оқу мақсаты → анықтама мен ғылыми мағынасы → формула (қорытылуымен) → шешілген мысалдар.",
        "Формулаларды жаттап қана қоймай, өлшем бірліктерін ХБЖ жүйесінде міндетті түрде тексеріңіз.",
    ]

    tier_enum = HandbookTier.COMPREHENSIVE
    if compact.tier == "express":
        tier_enum = HandbookTier.EXPRESS
    elif compact.tier == "master_book":
        tier_enum = HandbookTier.MASTER_BOOK

    est_pages = (
        8
        if tier_enum == HandbookTier.EXPRESS
        else (36 if tier_enum == HandbookTier.MASTER_BOOK else 16)
    )

    # Convert formulas
    formula_items: list[FormulaItem] = []
    for f in compact.formulas:
        f_name = f.get("name", "Формула")
        f_latex = f.get("latex", "")
        f_exp = f.get("explanation", "")
        if f_latex:
            formula_items.append(FormulaItem(name=f_name, latex=f_latex, explanation=f_exp))

    # Worked example
    example_steps: list[SolutionStep] = []
    if compact.worked_steps:
        for idx, st in enumerate(compact.worked_steps, start=1):
            example_steps.append(
                SolutionStep(
                    step_number=idx,
                    description=st,
                    formula_latex="",
                    allocated_marks=1,
                    grading_descriptor=f"{idx}-қадам бойынша есептеу",
                )
            )
    else:
        example_steps.append(
            SolutionStep(
                step_number=1,
                description="Берілген шарт пен формула бойынша есептеу жүргізу",
                allocated_marks=1,
                grading_descriptor="Есептеуді дұрыс орындады",
            )
        )

    worked_ex = WorkedExample(
        example_id="Ex 1.1",
        title=f"Типтік есеп: {compact.title}",
        problem_statement=compact.worked_problem_statement
        or f"«{compact.title}» бойынша практикалық есептеу жүргізіңіз.",
        solution_steps=example_steps,
        final_answer=compact.worked_answer or "Есептеу аяқталды.",
        total_marks=len(example_steps),
    )

    # Self check questions
    self_checks: list[ExpressCheckQuestion] = []
    for q in compact.quiz_questions:
        self_checks.append(
            ExpressCheckQuestion(
                question=q.get("q", ""),
                correct_answer=q.get("a", ""),
                hint=q.get("hint", ""),
            )
        )

    # Sections construction
    sections: list[HandbookSection] = []
    spec_map: list[ExamSpecItem] = []

    if tier_enum != HandbookTier.EXPRESS:
        # 2 distinct subsections: Theory & Applied Problem Solving
        sec1 = HandbookSection(
            section_number="1.1",
            objective_code="10.1.1.1",
            title=f"{compact.title} негіздері мен заңдылықтары",
            definitions=compact.definitions
            or [
                {
                    "term": compact.title,
                    "definition": (compact.theory_summary or compact.title)[:120],
                }
            ],
            theory_text_md=compact.theory_summary
            or f"«{compact.title}» бойынша оқулық материалдары.",
            formulas=formula_items[: len(formula_items) // 2 + 1]
            if len(formula_items) > 1
            else formula_items,
            key_laws_and_rules=compact.key_laws_and_rules
            or ["Негізгі заңдылықтар мен қағидаларды есте сақтаңыз."],
            pitfalls_and_traps=compact.pitfalls_and_traps
            or ["Өлшем бірліктері мен таңбаларды шатастырмаңыз."],
            worked_examples=[],
            self_check_questions=self_checks[:1]
            or [
                ExpressCheckQuestion(
                    question=f"«{compact.title}» ұғымының физикалық мағынасы қандай?",
                    correct_answer="Негізгі теориялық тұжырым.",
                )
            ],
        )

        sec2 = HandbookSection(
            section_number="1.2",
            objective_code="10.1.1.2",
            title="Есептер шығару әдістемесі және контекстік қолдану",
            definitions=[],
            theory_text_md="Емтиханда жоғары балл жинау үшін есептің берілгенін ХБЖ жүйесіне келтіріп, формулаларды ретімен қолдану қажет.",
            formulas=formula_items[len(formula_items) // 2 + 1 :] if len(formula_items) > 1 else [],
            key_laws_and_rules=[
                "Әрбір сандық жауаптың соңында физикалық өлшем бірлігін міндетті түрде жазыңыз."
            ],
            pitfalls_and_traps=["Аралық есептеулерде сандарды ерте дөңгелектеуден аулақ болыңыз."],
            worked_examples=[worked_ex],
            self_check_questions=self_checks[1:]
            if len(self_checks) > 1
            else [
                ExpressCheckQuestion(
                    question="Шыққан жауаптың дұрыстығын өлшем бірлік арқылы қалай тексеруге болады?",
                    correct_answer="Формула бойынша бірліктерді қысқарту арқылы.",
                )
            ],
        )
        sections = [sec1, sec2]

        spec_map = [
            ExamSpecItem(
                objective_code="10.1.1.1",
                description_kz=f"«{compact.title}» бойынша негізгі ұғымдарды түсіну және қолдану",
                description_ru=f"Понимание сущности темы «{compact.title}»",
                cognitive_level="Білу және түсіну",
                question_ref="№1",
                section_ref="Бөлім 1.1",
                max_points=2,
            ),
            ExamSpecItem(
                objective_code="10.1.1.2",
                description_kz=f"«{compact.title}» формулаларын пайдаланып есептеулер жүргізу",
                description_ru=f"Применение формул по теме «{compact.title}» для решения задач",
                cognitive_level="Қолдану",
                question_ref="№2",
                section_ref="Бөлім 1.2",
                max_points=3,
            ),
        ]
    else:
        # Express single section
        sec = HandbookSection(
            section_number="1",
            objective_code="10.1.1.1",
            title=f"{compact.title} негіздері мен заңдылықтары",
            definitions=compact.definitions
            or [
                {
                    "term": compact.title,
                    "definition": (compact.theory_summary or compact.title)[:120],
                }
            ],
            theory_text_md=compact.theory_summary
            or f"«{compact.title}» бойынша оқулық материалдары.",
            formulas=formula_items,
            key_laws_and_rules=compact.key_laws_and_rules
            or ["Негізгі заңдылықтар мен қағидаларды есте сақтаңыз."],
            pitfalls_and_traps=compact.pitfalls_and_traps
            or ["Өлшем бірліктері мен таңбаларды шатастырмаңыз."],
            worked_examples=[worked_ex],
            self_check_questions=self_checks
            or [
                ExpressCheckQuestion(
                    question=f"«{compact.title}» дегеніміз не?",
                    correct_answer="Негізгі тақырыптық ұғым.",
                )
            ],
        )
        sections = [sec]
        spec_map = [
            ExamSpecItem(
                objective_code="10.1.1.1",
                description_kz=f"«{compact.title}» бойынша негізгі ұғымдарды түсіну және қолдану",
                description_ru=f"Понимание сущности темы «{compact.title}»",
                cognitive_level="Қолдану",
                question_ref="№1",
                section_ref="Бөлім 1",
                max_points=2,
            )
        ]

    # Exam simulator
    mcq_items: list[MultipleChoiceQuestion] = []
    for idx, m in enumerate(compact.mcq_test, start=1):
        opts = m.get("options", {"A": "Нұсқа 1", "B": "Нұсқа 2", "C": "Нұсқа 3", "D": "Нұсқа 4"})
        mcq_items.append(
            MultipleChoiceQuestion(
                number=idx,
                objective_code="10.1.1.1",
                text=m.get("text", f"«{compact.title}» бойынша сұрақ"),
                options=opts if isinstance(opts, dict) else {"A": str(opts)},
                correct_option=m.get("correct", "A"),
                explanation=m.get("explanation", ""),
                mark=1,
            )
        )

    # Structured question for Section B in exam simulator
    struct_items: list[StructuredQuestion] = []
    if compact.worked_problem_statement:
        sub_qs: list[SubQuestion] = []
        if compact.worked_steps:
            for s_idx, st in enumerate(compact.worked_steps[:2], start=1):
                sub_qs.append(
                    SubQuestion(
                        sub_label=f"{chr(96 + s_idx)})",
                        text=f"{st} бойынша есептеуді орындаңыз.",
                        allocated_marks=1,
                        criteria=[f"{s_idx}-қадам бойынша шешімді дұрыс жазды"],
                        model_answer=compact.worked_answer or "Дұрыс шешім орындалды.",
                    )
                )
        if not sub_qs:
            sub_qs.append(
                SubQuestion(
                    sub_label="a)",
                    text="Есептің шартын жазып, формуланы қорытыңыз.",
                    allocated_marks=1,
                    criteria=["Формуланы дұрыс таңдады"],
                    model_answer=compact.worked_answer or "Дұрыс шешім.",
                )
            )
        struct_items.append(
            StructuredQuestion(
                number=len(mcq_items) + 1,
                objective_code="10.1.1.2",
                context_text=compact.worked_problem_statement,
                sub_questions=sub_qs,
                total_marks=len(sub_qs),
            )
        )

    simulator = ExamSimulator(
        exam_title=f"«{compact.title}» бойынша 1-тоқсандық ТЖБ бақылау нұсқасы (35 балл, 80 мин)",
        duration_minutes=80,
        total_marks=35,
        passing_score=20,
        section_a_mcq=mcq_items,
        section_b_structured=struct_items,
    )

    # Glossary
    glossary: list[TrilingualTerm] = []
    for g in compact.glossary_terms:
        glossary.append(
            TrilingualTerm(
                kz=g.get("kz", ""),
                ru=g.get("ru", ""),
                en=g.get("en", ""),
                definition="",
            )
        )

    return SuperHandbookSchema(
        metadata=HandbookMetadata(
            title=f"{compact.subject} 10: {compact.title}",
            subtitle="1-тоқсан: қысқа оқулық және ТЖБ-ға (СОЧ) дайындық кешені",
            subject=subj_cat,
            grade=10,
            term=1,
            exam_type="ТЖБ (СОЧ)",
            academic_year="2026-2027",
            target_tags=tags,
            language="kz",
            tier=tier_enum,
            estimated_pages=est_pages,
        ),
        study_guide_tips=tips,
        exam_spec_map=spec_map,
        sections=sections,
        exam_simulator=simulator,
        formula_cheat_sheet=formula_items,
        trilingual_glossary=glossary,
    )
