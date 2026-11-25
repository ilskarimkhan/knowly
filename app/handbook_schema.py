"""app/handbook_schema.py - Schema for Publishing-Grade Study Guides and Exam Handbooks.

Designed according to NIS/BIL, Kazakhstan national curriculum (Оқулық / ТЖБ / СОЧ),
and Cambridge Assessment International Education (CAIE) standards.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, model_validator


class SubjectCategory(str, Enum):
    PHYSICS = "Физика"
    MATHEMATICS = "Математика"
    BIOLOGY = "Биология"
    CHEMISTRY = "Химия"
    HISTORY = "Всемирная история"
    INFORMATICS = "Информатика"
    GEOGRAPHY = "География"
    LITERATURE = "Литература"
    ECONOMICS = "Экономика"
    LAW = "Право"
    PSYCHOLOGY = "Психология"


class SubjectProfile(str, Enum):
    """Pedagogical profile determining book structure, depth, formulas, and visual tooling."""

    QUANTITATIVE = (
        "quantitative"  # Math, Physics, Chemistry (formula derivation, calculations, SymPy)
    )
    NATURAL_SCIENCE = (
        "natural_science"  # Biology, Anatomy, Geography (Structure -> Mechanism -> Function)
    )
    HUMANITIES = "humanities"  # History, Law, Literature (Chronology, causes, events, consequences)


def detect_subject_profile(topic: str = "", subject: str = "") -> SubjectProfile:
    """Classifies subject and topic into one of the three core pedagogical profiles."""
    t = (topic or "").lower()
    s = (subject or "").lower()
    comb = f"{t} {s}"

    if any(
        k in comb
        for k in (
            "биолог",
            "нейрон",
            "синапс",
            "клетк",
            "жасуша",
            "анатом",
            "физиолог",
            "эколог",
            "географ",
            "генетик",
            "днк",
            "рнк",
            "нәруыз",
            "белок",
            "фермент",
            "ботан",
            "зоолог",
            "эволюц",
            "организм",
            "иммун",
            "митоз",
            "мейоз",
            "нервн",
            "жүйке",
        )
    ):
        return SubjectProfile.NATURAL_SCIENCE

    if any(
        k in comb
        for k in (
            "истор",
            "тарих",
            "прав",
            "құқық",
            "литератур",
            "әдебиет",
            "философ",
            "обществознан",
            "социолог",
            "психолог",
        )
    ):
        return SubjectProfile.HUMANITIES

    return SubjectProfile.QUANTITATIVE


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
    name_kz: str = Field("", description="Атауы қазақша (напр. 'бастапқы жылдамдық')")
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


def expand_compact_to_super_handbook(
    compact: CompactHandbookSchema, lang: str = "kz"
) -> SuperHandbookSchema:
    """Expands compact LLM-generated data into a full, publishing-grade SuperHandbookSchema.

    Guarantees strict monolingual output: Kazakh ('kz') or Russian ('ru').
    """
    clean_lang = "ru" if str(lang).lower().startswith("ru") else "kz"
    subj_cat = SubjectCategory.GENERAL
    for s_enum in SubjectCategory:
        if s_enum.value.lower() == compact.subject.lower():
            subj_cat = s_enum
            break

    tags = compact.target_tags or (
        [f"#{compact.subject}", "#Учебник", "#СОЧ", "#Подготовка"]
        if clean_lang == "ru"
        else [f"#{compact.subject}", "#Оқулық", "#ТЖБ", "#Дайындық"]
    )
    if clean_lang == "ru":
        tips = compact.study_tips or [
            "Каждый раздел: цель обучения → научное определение → формулы с выводом → разобранные примеры (в формате СОЧ с критериями оценивания).",
            "Не заучивайте формулы механически, обязательно проверяйте размерности величин в системе СИ.",
            "Внимательно изучите блок типичных ошибок на экзамене, обратите внимание на знаки величин и условия применимости законов.",
            "Выполните итоговый тренировочный вариант СОЧ на время (80 мин) и сверьте решения со схемой выставления баллов.",
        ]
    else:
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
        f_name = f.get("name", "Ключевая формула" if clean_lang == "ru" else "Формула")
        f_latex = f.get("latex", "")
        f_exp = f.get("explanation", "")
        if f_latex:
            formula_items.append(FormulaItem(name=f_name, latex=f_latex, explanation=f_exp))

    # Worked example
    example_steps: list[SolutionStep] = []
    if compact.worked_steps:
        for idx, st in enumerate(compact.worked_steps, start=1):
            descriptor = (
                f"Вычисления по шагу {idx}"
                if clean_lang == "ru"
                else f"{idx}-қадам бойынша есептеу"
            )
            example_steps.append(
                SolutionStep(
                    step_number=idx,
                    description=st,
                    formula_latex="",
                    allocated_marks=1,
                    grading_descriptor=descriptor,
                )
            )
    else:
        desc_default = (
            "Вычисления по заданным условиям и формуле"
            if clean_lang == "ru"
            else "Берілген шарт пен формула бойынша есептеу жүргізу"
        )
        crit_default = (
            "Правильно выполнил расчет" if clean_lang == "ru" else "Есептеуді дұрыс орындады"
        )
        example_steps.append(
            SolutionStep(
                step_number=1,
                description=desc_default,
                allocated_marks=1,
                grading_descriptor=crit_default,
            )
        )

    ex_title = (
        f"Типовая задача: {compact.title}"
        if clean_lang == "ru"
        else f"Типтік есеп: {compact.title}"
    )
    ex_default_stmt = (
        f"Выполните практический расчет по теме «{compact.title}»."
        if clean_lang == "ru"
        else f"«{compact.title}» бойынша практикалық есептеу жүргізіңіз."
    )
    ex_default_ans = "Вычисления успешно завершены." if clean_lang == "ru" else "Есептеу аяқталды."
    worked_ex = WorkedExample(
        example_id="Ex 1.1",
        title=ex_title,
        problem_statement=compact.worked_problem_statement or ex_default_stmt,
        solution_steps=example_steps,
        final_answer=compact.worked_answer or ex_default_ans,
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
        sec1_title = (
            f"{compact.title}: теоретические основы и закономерности"
            if clean_lang == "ru"
            else f"{compact.title} негіздері мен заңдылықтары"
        )
        sec1_theory_default = (
            f"Учебные материалы по теме «{compact.title}»."
            if clean_lang == "ru"
            else f"«{compact.title}» бойынша оқулық материалдары."
        )
        sec1_laws_default = (
            ["Запомните ключевые закономерности и принципы."]
            if clean_lang == "ru"
            else ["Негізгі заңдылықтар мен қағидаларды есте сақтаңыз."]
        )
        sec1_pitfalls_default = (
            ["Обращайте внимание на условия применимости формул и знаки выражений."]
            if clean_lang == "ru"
            else ["Формулалардың қолданылу шарттары мен таңбаларына мұқият болыңыз."]
        )
        sec1_q_default = (
            f"В чем заключается ключевой смысл понятия «{compact.title}»?"
            if clean_lang == "ru"
            else f"«{compact.title}» ұғымының негізгі мәні қандай?"
        )
        sec1_ans_default = (
            "Ключевое теоретическое положение."
            if clean_lang == "ru"
            else "Негізгі теориялық тұжырым."
        )

        sec1 = HandbookSection(
            section_number="1.1",
            objective_code="10.1.1.1",
            title=sec1_title,
            definitions=compact.definitions
            or [
                {
                    "term": compact.title,
                    "definition": (compact.theory_summary or compact.title)[:120],
                }
            ],
            theory_text_md=compact.theory_summary or sec1_theory_default,
            formulas=formula_items[: len(formula_items) // 2 + 1]
            if len(formula_items) > 1
            else formula_items,
            key_laws_and_rules=compact.key_laws_and_rules or sec1_laws_default,
            pitfalls_and_traps=compact.pitfalls_and_traps or sec1_pitfalls_default,
            worked_examples=[],
            self_check_questions=self_checks[:1]
            or [
                ExpressCheckQuestion(
                    question=sec1_q_default,
                    correct_answer=sec1_ans_default,
                )
            ],
        )

        sec2_title = (
            "Методика решения типовых задач и контекстное применение"
            if clean_lang == "ru"
            else "Есептер шығару әдістемесі және контекстік қолдану"
        )
        sec2_theory = (
            f"Для успешного решения задач по теме «{compact.title}» последовательно применяйте базовые алгоритмы и обосновывайте каждый шаг преобразований."
            if clean_lang == "ru"
            else f"«{compact.title}» тақырыбы бойынша есептерді шешу үшін базалық алгоритмдерді ретімен қолданып, әрбір қадамды негіздеңіз."
        )
        sec2_laws = (
            [
                "Четко проверяйте промежуточные вычисления и соответствие полученного ответа вопросу задачи."
            ]
            if clean_lang == "ru"
            else ["Аралық есептеулер мен алынған жауаптың есеп шартына сәйкестігін тексеріңіз."]
        )
        sec2_pitfalls = (
            [
                "Внимательно проверяйте допустимые значения переменных и промежуточные преобразования."
            ]
            if clean_lang == "ru"
            else ["Айнымалылардың анықталу облысы мен аралық түрлендірулерді мұқият тексеріңіз."]
        )
        sec2_q = (
            f"Как проверить корректность решения задачи по теме «{compact.title}»?"
            if clean_lang == "ru"
            else f"«{compact.title}» тақырыбындағы есептің шешімін қалай тексеруге болады?"
        )
        sec2_ans = (
            "Путем обратной подстановки и проверки граничных условий."
            if clean_lang == "ru"
            else "Кері қою және шекаралық мәндерді тексеру арқылы."
        )

        sec2 = HandbookSection(
            section_number="1.2",
            objective_code="10.1.1.2",
            title=sec2_title,
            definitions=[],
            theory_text_md=sec2_theory,
            formulas=formula_items[len(formula_items) // 2 + 1 :] if len(formula_items) > 1 else [],
            key_laws_and_rules=sec2_laws,
            pitfalls_and_traps=sec2_pitfalls,
            worked_examples=[worked_ex],
            self_check_questions=self_checks[1:]
            if len(self_checks) > 1
            else [
                ExpressCheckQuestion(
                    question=sec2_q,
                    correct_answer=sec2_ans,
                )
            ],
        )
        sections = [sec1, sec2]

        spec_cog1 = "Знание и понимание" if clean_lang == "ru" else "Білу және түсіну"
        spec_cog2 = "Применение" if clean_lang == "ru" else "Қолдану"
        spec_sec_ref1 = "Раздел 1.1" if clean_lang == "ru" else "Бөлім 1.1"
        spec_sec_ref2 = "Раздел 1.2" if clean_lang == "ru" else "Бөлім 1.2"

        spec_map = [
            ExamSpecItem(
                objective_code="10.1.1.1",
                description_kz=f"«{compact.title}» бойынша негізгі ұғымдарды түсіну және қолдану",
                description_ru=f"Понимание сущности темы «{compact.title}»",
                cognitive_level=spec_cog1,
                question_ref="№1",
                section_ref=spec_sec_ref1,
                max_points=2,
            ),
            ExamSpecItem(
                objective_code="10.1.1.2",
                description_kz=f"«{compact.title}» формулаларын пайдаланып есептеулер жүргізу",
                description_ru=f"Применение формул по теме «{compact.title}» для решения задач",
                cognitive_level=spec_cog2,
                question_ref="№2",
                section_ref=spec_sec_ref2,
                max_points=3,
            ),
        ]
    else:
        # Express single section
        sec_title = (
            f"{compact.title}: основы и закономерности"
            if clean_lang == "ru"
            else f"{compact.title} негіздері мен заңдылықтары"
        )
        sec_theory = (
            compact.theory_summary or f"Учебные материалы по теме «{compact.title}»."
            if clean_lang == "ru"
            else compact.theory_summary or f"«{compact.title}» бойынша оқулық материалдары."
        )
        sec = HandbookSection(
            section_number="1",
            objective_code="10.1.1.1",
            title=sec_title,
            definitions=compact.definitions
            or [
                {
                    "term": compact.title,
                    "definition": (compact.theory_summary or compact.title)[:120],
                }
            ],
            theory_text_md=sec_theory,
            formulas=formula_items,
            key_laws_and_rules=compact.key_laws_and_rules
            or (
                ["Запомните фундаментальные правила и принципы."]
                if clean_lang == "ru"
                else ["Негізгі заңдылықтар мен қағидаларды есте сақтаңыз."]
            ),
            pitfalls_and_traps=compact.pitfalls_and_traps
            or (
                ["Не путайте знаки и математические свойства выражений."]
                if clean_lang == "ru"
                else ["Өрнектердің таңбалары мен қасиеттерін шатастырмаңыз."]
            ),
            worked_examples=[worked_ex],
            self_check_questions=self_checks
            or [
                ExpressCheckQuestion(
                    question=f"Что такое «{compact.title}»?"
                    if clean_lang == "ru"
                    else f"«{compact.title}» дегеніміз не?",
                    correct_answer="Ключевое понятие темы."
                    if clean_lang == "ru"
                    else "Негізгі тақырыптық ұғым.",
                )
            ],
        )
        sections = [sec]
        spec_map = [
            ExamSpecItem(
                objective_code="10.1.1.1",
                description_kz=f"«{compact.title}» бойынша негізгі ұғымдарды түсіну және қолдану",
                description_ru=f"Понимание сущности темы «{compact.title}»",
                cognitive_level="Применение" if clean_lang == "ru" else "Қолдану",
                question_ref="№1",
                section_ref="Раздел 1" if clean_lang == "ru" else "Бөлім 1",
                max_points=2,
            )
        ]

    # Exam simulator
    mcq_items: list[MultipleChoiceQuestion] = []
    default_q_text = (
        f"Вопрос по теме «{compact.title}»"
        if clean_lang == "ru"
        else f"«{compact.title}» бойынша сұрақ"
    )
    default_opts = (
        {"A": "Вариант 1", "B": "Вариант 2", "C": "Вариант 3", "D": "Вариант 4"}
        if clean_lang == "ru"
        else {"A": "Нұсқа 1", "B": "Нұсқа 2", "C": "Нұсқа 3", "D": "Нұсқа 4"}
    )
    for idx, m in enumerate(compact.mcq_test, start=1):
        opts = m.get("options", default_opts)
        mcq_items.append(
            MultipleChoiceQuestion(
                number=idx,
                objective_code="10.1.1.1",
                text=m.get("text", default_q_text),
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
                sub_label = f"{chr(96 + s_idx)})"
                sub_text = (
                    f"Выполните расчет по этапу: {st}."
                    if clean_lang == "ru"
                    else f"{st} бойынша есептеуді орындаңыз."
                )
                crit_text = (
                    f"Правильно выполнил решение этапа {s_idx}"
                    if clean_lang == "ru"
                    else f"{s_idx}-қадам бойынша шешімді дұрыс жазды"
                )
                sub_qs.append(
                    SubQuestion(
                        sub_label=sub_label,
                        text=sub_text,
                        allocated_marks=1,
                        criteria=[crit_text],
                        model_answer=compact.worked_answer
                        or (
                            "Правильное решение выполнено."
                            if clean_lang == "ru"
                            else "Дұрыс шешім орындалды."
                        ),
                    )
                )
        if not sub_qs:
            prompt_def = (
                "Запишите условие задачи и выведите рабочую формулу."
                if clean_lang == "ru"
                else "Есептің шартын жазып, формуланы қорытыңыз."
            )
            crit_def = (
                "Правильно выбрал формулу" if clean_lang == "ru" else "Формуланы дұрыс таңдады"
            )
            ans_def = compact.worked_answer or (
                "Правильное решение." if clean_lang == "ru" else "Дұрыс шешім."
            )
            sub_qs.append(
                SubQuestion(
                    sub_label="a)",
                    text=prompt_def,
                    allocated_marks=1,
                    criteria=[crit_def],
                    model_answer=ans_def,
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

    sim_title = (
        f"Тренировочный вариант СОЧ по теме «{compact.title}» (35 баллов, 80 мин)"
        if clean_lang == "ru"
        else f"«{compact.title}» бойынша 1-тоқсандық ТЖБ бақылау нұсқасы (35 балл, 80 мин)"
    )
    simulator = ExamSimulator(
        exam_title=sim_title,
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

    meta_subtitle = (
        "1 четверть: краткое учебное пособие и комплекс подготовки к СОЧ / ТЖБ"
        if clean_lang == "ru"
        else "1-тоқсан: қысқа оқулық және ТЖБ-ға (СОЧ) дайындық кешені"
    )
    meta_exam_type = "СОЧ (ТЖБ)" if clean_lang == "ru" else "ТЖБ (СОЧ)"
    meta_standard = (
        "Государственный стандарт Минпросвещения РК (профиль НИШ / БИЛ)"
        if clean_lang == "ru"
        else "ҚР Оқу-ағарту министрлігінің мемлекеттік стандарты (НЗМ / БИЛ бейіні)"
    )

    return SuperHandbookSchema(
        metadata=HandbookMetadata(
            title=f"{compact.subject} 10: {compact.title}",
            subtitle=meta_subtitle,
            subject=subj_cat,
            grade=10,
            term=1,
            exam_type=meta_exam_type,
            academic_year="2026-2027",
            curriculum_standard=meta_standard,
            target_tags=tags,
            language=clean_lang,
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


# ===========================================================================
# Multi-Stage Pipeline Schemas (Architect -> Chapter -> Visual -> Auditor)
# ===========================================================================


class PlannedVisualSpec(BaseModel):
    visual_id: str = Field(..., description="Уникальный идентификатор графика (напр. 'fig_1_1')")
    visual_tool: str = Field(
        "svg_diagram",
        description="Инструмент: 'web_image', 'svg_diagram', 'matplotlib_plot', 'user_asset'",
    )
    type: str = Field("svg", description="Тип визуализации ('svg' / 'image' / 'matplotlib')")
    description: str = Field(..., description="Подробное ТЗ для визуализации")
    caption: str = Field(..., description="Подпись к рисунку БЕЗ префикса 'Рис. N:'")
    layout_type: str = Field(
        "wide",
        description="Тип расположения: 'wide' (на всю ширину, 100%) или 'square' (в 2 колонки, 44%)",
    )
    anchor_subtopic: str = Field(
        "", description="Подраздел/подтема, к которой привязан график (напр. '1.4')"
    )
    chart_archetype: str = Field(
        "",
        description="Канонический архетип графика ('unit_circle', 'action_potential', 'conduction_velocity', 'enzyme_kinetics', 'waves', etc.)",
    )
    search_queries: list[str] = Field(
        default_factory=list,
        description="2-3 точных поисковых запроса на английском для web_image (напр. ['neuron anatomy diagram', 'motor neuron structure'])",
    )
    must_show: str = Field(
        "", description="Критерий отбора для web_image (что обязательно должно быть на схеме)"
    )


class ChapterPlanItem(BaseModel):
    chapter_num: int = Field(..., description="Порядковый номер главы (1, 2, ...)")
    title: str = Field(..., description="Название главы")
    goal: str = Field(..., description="Конкретная академическая цель обучения")
    subtopics: list[str] = Field(default_factory=list, description="Список ключевых подтем")
    required_tables: list[str] = Field(
        default_factory=list, description="Требуемые таблицы и сводки"
    )
    planned_visuals: list[PlannedVisualSpec] = Field(
        default_factory=list, description="Запланированные уникальные графики"
    )
    example_types: list[str] = Field(default_factory=list, description="Типы разбираемых примеров")


class ExamBlueprintTask(BaseModel):
    task_num: int = Field(..., description="Номер задания")
    chapter_num: int = Field(..., description="Номер связанной главы")
    topic: str = Field(..., description="Тематика задания")
    points: int = Field(..., description="Балл за задачу")


class ExamBlueprint(BaseModel):
    duration_min: int = Field(40, description="Длительность экзамена в минутах")
    total_points: int = Field(30, description="Суммарный балл за экзамен")
    section_a_count: int = Field(10, description="Количество заданий с выбором ответа")
    section_a_points_each: int = Field(1, description="Балл за каждое задание секции A")
    section_b_tasks: list[ExamBlueprintTask] = Field(
        default_factory=list, description="Структурированные задания секции B"
    )


class SpecMapItem(BaseModel):
    goal_code: str = Field(..., description="Код цели обучения")
    skill: str = Field(..., description="Проверяемый навык")
    chapter_num: int = Field(..., description="Номер главы")
    task_numbers: str = Field(..., description="Номера задач на экзамене")
    points: int = Field(..., description="Суммарный балл по цели")


class HandbookPlanSchema(BaseModel):
    """Этап 1: Архитектурный план учебного пособия."""

    title: str = Field(..., description="Академический заголовок пособия")
    subtitle: str = Field("", description="Подзаголовок / описание")
    subject_profile: str = Field(
        "quantitative",
        description="Профиль предмета: 'quantitative' / 'natural_science' / 'humanities'",
    )
    short_slug: str = Field(
        "",
        description="Короткий слаг для имени файла (напр. 'biologiya_10_neyronnye_svyazi')",
    )
    study_tips: list[str] = Field(default_factory=list, description="Методические советы")
    spec_map: list[SpecMapItem] = Field(
        default_factory=list, description="Карта спецификации экзамена"
    )
    chapters: list[ChapterPlanItem] = Field(..., description="Список глав пособия (минимум 5-8)")
    exam_blueprint: ExamBlueprint = Field(..., description="Чертёж экзаменационного варианта")


# --- Этап 2: Схемы для Chapter Writer ---


class TheoryFormula(BaseModel):
    name: str = Field(..., description="Точное название формулы")
    latex: str = Field(..., description="Формула в LaTeX без знаков доллара")
    meaning: str = Field("", description="Назначение и условия применения")


class TheoryTable(BaseModel):
    title: str = Field(..., description="Название таблицы")
    headers: list[str] = Field(..., description="Заголовки столбцов")
    rows: list[list[str]] = Field(..., description="Строки таблицы")


class TheorySection(BaseModel):
    subheading: str = Field(..., description="Подзаголовок параграфа (напр. '1.1 ...')")
    explanation: str = Field(..., description="Глубокое объяснение теории с $LaTeX$ формулами")
    derivation: str | None = Field(None, description="Пошаговый вывод формулы (если применимо)")
    formulas: list[TheoryFormula] = Field(default_factory=list, description="Формулы")
    tables: list[TheoryTable] = Field(default_factory=list, description="Справочные таблицы")


class DefinitionItem(BaseModel):
    term: str = Field(..., description="Термин")
    definition: str = Field(..., description="Определение")


class CommonTrapItem(BaseModel):
    mistake: str = Field(..., description="Типичная ошибка на экзамене")
    correction: str = Field("", description="Как правильно и почему")


class SolutionStepItem(BaseModel):
    action: str = Field(..., description="Описание действия и обоснование")
    math: str = Field("", description="Математическая выкладка в LaTeX без $")
    point_award: int = Field(1, description="Присуждаемый балл")


class WorkedExampleItem(BaseModel):
    title: str = Field(..., description="Название примера (базовый / формат СОЧ / олимпиадный)")
    points: int = Field(3, description="Суммарный балл")
    problem: str = Field(..., description="Условие задачи")
    steps: list[SolutionStepItem] = Field(default_factory=list, description="Пошаговое решение")
    final_answer: str = Field("", description="Окончательный ответ в $LaTeX$")


class SelfCheckItem(BaseModel):
    id: str = Field(..., description="Номер вопроса (напр. '1.1')")
    question: str = Field(..., description="Текст вопроса БЕЗ ответа")
    hint: str = Field("", description="Краткая подсказка")
    answer: str = Field("", description="Правильный ответ для блока ключей в конце книги")


class ChapterContentSchema(BaseModel):
    """Этап 2: Полное содержание одной главы."""

    chapter_num: int = Field(1, description="Номер главы")
    title: str = Field("Теоретический раздел", description="Название главы")
    learning_goal: str = Field("Изучение теоретического материала", description="Цель обучения")
    definitions: list[DefinitionItem] = Field(default_factory=list, description="Определения")
    theory_sections: list[TheorySection] = Field(
        default_factory=list, description="Теоретические подразделы"
    )
    remember_box: list[str] = Field(default_factory=list, description="Блок «Важное правило»")
    common_traps: list[CommonTrapItem] = Field(
        default_factory=list, description="Блок «Типичные ошибки»"
    )
    worked_examples: list[WorkedExampleItem] = Field(
        default_factory=list, description="Разобранные примеры с баллами"
    )
    self_check: list[SelfCheckItem] = Field(
        default_factory=list, description="Вопросы для самопроверки"
    )
    glossary_terms: list[dict[str, str]] = Field(
        default_factory=list, description="Термины для глоссария (kz, ru, en)"
    )

    @model_validator(mode="before")
    @classmethod
    def populate_defaults(cls, data: Any) -> Any:
        if isinstance(data, dict):
            # Unwrap if LLM nested chapter under a wrapper key like {"chapter": {...}}
            for wrap_key in ("chapter", "chapter_content", "data", "result"):
                if (
                    wrap_key in data
                    and isinstance(data[wrap_key], dict)
                    and "theory_sections" not in data
                ):
                    data = dict(data[wrap_key])
                    break
            if not data.get("title") and data.get("chapter_title"):
                data["title"] = data["chapter_title"]
            if not data.get("title"):
                data["title"] = f"Раздел {data.get('chapter_num', 1)}"
            if not data.get("learning_goal") and data.get("goal"):
                data["learning_goal"] = data["goal"]
        return data


# --- Этап 4: Схемы для Exam & Auditor ---


class ExamMCQItem(BaseModel):
    num: int = Field(..., description="Номер задания")
    goal_code: str = Field(..., description="Код цели обучения")
    question: str = Field(..., description="Текст вопроса с формулами в $LaTeX$")
    options: dict[str, str] = Field(..., description="Варианты A, B, C, D")
    points: int = Field(1, description="Балл")
    correct: str = Field(..., description="Верный вариант ('A', 'B', 'C', 'D')")
    explanation: str = Field("", description="Обоснование ответа")


class ExamSubtaskItem(BaseModel):
    label: str = Field(..., description="Подпункт ('a)', 'b)', 'c)')")
    question: str = Field(..., description="Условие подпункта БЕЗ спойлеров")
    points: int = Field(..., description="Балл за подпункт")
    solution: str = Field(..., description="Полное эталонное решение")
    descriptor: str = Field(..., description="Критерий оценивания")


class ExamStructuredTaskItem(BaseModel):
    num: int = Field(..., description="Номер задания")
    goal_code: str = Field(..., description="Код цели")
    context: str = Field(..., description="Общий контекст задачи")
    subtasks: list[ExamSubtaskItem] = Field(..., description="Подпункты задачи")


class ExamVariantData(BaseModel):
    duration_min: int = Field(40, description="Время в минутах")
    total_points: int = Field(30, description="Суммарный балл")
    section_a: list[ExamMCQItem] = Field(default_factory=list, description="Секция A (тесты)")
    section_b: list[ExamStructuredTaskItem] = Field(
        default_factory=list, description="Секция B (развернутые задания)"
    )


class ExamSectionASchema(BaseModel):
    """Секция A: Тестовые задания СОЧ (8-10 вопросов)."""

    section_a: list[ExamMCQItem] = Field(
        ..., description="Список тестовых вопросов с выбором ответа"
    )


class ExamSectionBSchema(BaseModel):
    """Секция B: Структурированные задачи СОЧ (4-5 задач)."""

    section_b: list[ExamStructuredTaskItem] = Field(
        ..., description="Список структурированных контекстных задач"
    )


class ExamAuditorSchema(BaseModel):
    """Этап 4: Результат работы Exam & Auditor."""

    exam: ExamVariantData = Field(..., description="Новый экзаменационный вариант")
    corrected_formula_sheet: list[dict[str, Any]] = Field(
        default_factory=list, description="Проверенная шпаргалка формул по темам"
    )
    corrected_glossary: list[dict[str, str]] = Field(
        default_factory=list, description="Проверенный трехъязычный глоссарий"
    )
    qa_flags: list[str] = Field(
        default_factory=list, description="Замеченные и исправленные огрехи"
    )


class MetricCardItem(BaseModel):
    parameter: str = Field(..., description="Название параметра")
    value: str = Field(..., description="Значение / диапазон")
    significance: str = Field("", description="Научный смысл и роль в системе")


class CauseEffectItem(BaseModel):
    trigger: str = Field(..., description="Первичный фактор")
    mechanism: str = Field("", description="Промежуточный механизм")
    outcome: str = Field(..., description="Итоговое проявление")


class CriticalDistinctionItem(BaseModel):
    concept_a: str = Field(..., description="Понятие А")
    concept_b: str = Field(..., description="Понятие Б")
    key_difference: str = Field(..., description="В чем главное различие и частая ошибка")


class OnePageSynthesisSchema(BaseModel):
    title: str = Field(
        "Экспресс-синтез ключевых закономерностей", description="Заголовок сводки"
    )
    key_metrics: list[MetricCardItem] = Field(
        default_factory=list, description="Ключевые численные показатели"
    )
    cause_effect_chains: list[CauseEffectItem] = Field(
        default_factory=list, description="Причинно-следственные связи"
    )
    critical_distinctions: list[CriticalDistinctionItem] = Field(
        default_factory=list, description="Блок «Не путать»"
    )
    rapid_checklist: list[str] = Field(
        default_factory=list, description="Чек-лист для самопроверки"
    )

