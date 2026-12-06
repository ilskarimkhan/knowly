"""Curated and generative high-yield study notes, downloadable files, and flashcards."""

import asyncio
import json
import re
from uuid import uuid4

from pydantic import BaseModel, Field

from app.db import changed, revision
from app.handbook_i18n import detect_document_language
from app.handbook_schema import (
    CompactHandbookSchema,
    ExamSimulator,
    ExamSpecItem,
    ExpressCheckQuestion,
    FormulaItem,
    FormulaVariable,
    HandbookMetadata,
    HandbookSection,
    HandbookTier,
    MultipleChoiceQuestion,
    SolutionStep,
    StructuredQuestion,
    SubjectCategory,
    SubQuestion,
    SuperHandbookSchema,
    TrilingualTerm,
    WorkedExample,
    expand_compact_to_super_handbook,
)

# High-yield curated knowledge base for instant zero-token responses
CURATED_NOTES = {
    "кулон": {
        "title": "Закон Кулона и электростатика",
        "subject": "Физика",
        "formulas": [
            "F = k · |q₁ · q₂| / r²",
            "k = 1 / (4πε₀) ≈ 9 · 10⁹ Н·м²/Кл²",
            "F_среда = F_вакуум / ε",
        ],
        "summary": (
            "📌 **Закон Кулона**\n"
            "Сила взаимодействия двух точечных неподвижных зарядов в вакууме прямо пропорциональна произведению модулей зарядов и обратно пропорциональна квадрату расстояния между ними.\n\n"
            "📐 **Формула:**\n"
            "`F = k · (|q₁| · |q₂|) / r²`\n"
            "• `F` — сила Кулона (Ньютоны, Н)\n"
            "• `q₁, q₂` — величины зарядов (Кулоны, Кл)\n"
            "• `r` — расстояние между зарядами (метры, м)\n"
            "• `k ≈ 9 · 10⁹ Н·м²/Кл²` — коэффициент пропорциональности\n\n"
            "💡 **Подводные камни на экзаменах:**\n"
            "1. Заряды должны быть точечными (размеры тел пренебрежимо малы по сравнению с расстоянием).\n"
            "2. Если заряды в среде (вода, керосин), сила уменьшается в `ε` раз: `F = F₀ / ε` (у воды ε = 81!).\n"
            "3. Одноимённые заряды отталкиваются (+ и +; - и -), разноимённые притягиваются (+ и -).\n\n"
            "✍️ **Пример задачи:**\n"
            "Два заряда `q₁ = 2 мкКл` (2·10⁻⁶ Кл) и `q₂ = 4 мкКл` находятся на расстоянии `r = 0.2 м` в воздухе.\n"
            "Решение: `F = 9·10⁹ · (2·10⁻⁶ · 4·10⁻⁶) / 0.04 = 72·10⁻³ / 0.04 = 1.8 Н`.\n"
            "Ответ: Сила отталкивания равна 1.8 Н."
        ),
        "cards": [
            {
                "q": "Как изменится сила Кулона, если расстояние между зарядами увеличить в 3 раза?",
                "a": "Уменьшится в 9 раз, так как сила обратно пропорциональна квадрату расстояния (r²).",
            },
            {
                "q": "В чем физический смысл диэлектрической проницаемости среды ε?",
                "a": "Показывает, во сколько раз сила взаимодействия зарядов в данной среде меньше, чем в вакууме.",
            },
            {
                "q": "Как взаимодействуют два заряда с противоположными знаками?",
                "a": "Притягиваются друг к другу вдоль прямой, соединяющей их центры.",
            },
        ],
    },
    "кинематик": {
        "title": "Основы кинематики: прямолинейное движение",
        "subject": "Физика",
        "formulas": [
            "v(t) = v₀ + a·t",
            "s(t) = v₀·t + (a·t²) / 2",
            "v² - v₀² = 2·a·s",
        ],
        "summary": (
            "📌 **Равноускоренное движение**\n"
            "Движение, при котором скорость тела за любые равные промежутки времени изменяется на одинаковую величину (`a = const`).\n\n"
            "📐 **Ключевые формулы:**\n"
            "• Скорость: `v = v₀ + at`\n"
            "• Перемещение: `s = v₀t + at²/2`\n"
            "• Формула без времени: `v² - v₀² = 2as`\n\n"
            "💡 **Подводные камни:**\n"
            "1. Знаки проекций! Если тело тормозит, проекция ускорения отрицательна (`a < 0`).\n"
            "2. При свободном падении вертикально вверх в верхней точке `v = 0`, а ускорение `g ≈ 9.8 м/с²` направлено вниз."
        ),
        "cards": [
            {
                "q": "Чему равна скорость тела в наивысшей точке при броске вертикально вверх?",
                "a": "Скорость равна 0 м/с, после чего тело начинает ускоренное падение вниз под действием силы тяжести.",
            },
            {
                "q": "Какая формула связывает начальную скорость, конечную скорость и перемещение без времени?",
                "a": "v² - v₀² = 2·a·s",
            },
        ],
    },
    "квадратн": {
        "title": "Квадратные уравнения и теорема Виета",
        "subject": "Математика",
        "formulas": [
            "ax² + bx + c = 0",
            "D = b² - 4ac",
            "x₁,₂ = (-b ± √D) / (2a)",
            "x₁ + x₂ = -b/a,  x₁ · x₂ = c/a",
        ],
        "summary": (
            "📌 **Квадратное уравнение**\n"
            "Уравнение вида `ax² + bx + c = 0`, где `a ≠ 0`.\n\n"
            "📐 **Дискриминант:**\n"
            "• `D > 0` — 2 различных корня: `x = (-b ± √D)/(2a)`\n"
            "• `D = 0` — 1 корень (кратности 2): `x = -b/(2a)`\n"
            "• `D < 0` — действительных корней нет\n\n"
            "💡 **Теорема Виета:**\n"
            "Для приведенного уравнения `x² + px + q = 0`:\n"
            "`x₁ + x₂ = -p`,  `x₁ · x₂ = q`."
        ),
        "cards": [
            {
                "q": "Сколько действительных корней имеет квадратное уравнение при D < 0?",
                "a": "0 действительных корней (график параболы не пересекает ось OX).",
            },
            {
                "q": "Чему равна сумма корней уравнения x² - 7x + 12 = 0 по теореме Виета?",
                "a": "Сумма корней равна 7 (коэффициент b с противоположным знаком). Сами корни: 3 и 4.",
            },
        ],
    },
}


ACADEMIC_SUBJECT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Биология": (
        "фотосинтез",
        "митоз",
        "мейоз",
        "клетк",
        "хлоропласт",
        "днк",
        "рнк",
        "эволюци",
        "экосистем",
        "организм",
        "генетик",
        "анатоми",
        "бактери",
        "вирус",
        "ботаник",
        "зоолог",
        "растени",
        "животн",
        "ткани",
        "белок",
        "липид",
        "дыхание",
        "биосфер",
    ),
    "Химия": (
        "реакци",
        "кислот",
        "основан",
        "щелоч",
        "таблиц менделеев",
        "моль",
        "окислен",
        "восстановлен",
        "органик",
        "валентност",
        "раствор",
        "осадок",
        "гидролиз",
        "электролиз",
        "углеводород",
        "алкан",
        "алкен",
        "периодическ",
        "атомн",
        "ковалентн",
    ),
    "Физика": (
        "механик",
        "кинематик",
        "динамик",
        "кулон",
        "ньютон",
        "энерги",
        "колебан",
        "оптик",
        "термодинамик",
        "закон ома",
        "ток",
        "напряжен",
        "гравитаци",
        "квант",
        "ядерн",
        "маятник",
        "линз",
        "импульс",
        "тяготен",
        "электромагнит",
        "давлен",
        "паскал",
    ),
    "Математика": (
        "интеграл",
        "производн",
        "дифференциал",
        "функци",
        "предел",
        "геометри",
        "тригонометри",
        "логарифм",
        "матриц",
        "вектор",
        "пифагор",
        "вероятност",
        "уравнени",
        "корень",
        "график функци",
        "стереометри",
        "планиметри",
    ),
    "История": (
        "война",
        "отечествен",
        "революци",
        "царь",
        "император",
        "век",
        "битва",
        "реформ",
        "ссср",
        "рим",
        "древн",
        "средневеков",
        "феодализм",
        "княз",
        "государств",
        "парти",
        "договор",
    ),
    "Информатика": (
        "алгоритм",
        "python",
        "структур данн",
        "баз данн",
        "нейро",
        "нейрон",
        "нейросет",
        "машинн обучен",
        "глубок обучен",
        "искусствен интеллект",
        "ai",
        "ии",
        "сеть",
        "sql",
        "ооп",
        "код",
        "программ",
        "интернет",
        "api",
        "процессор",
    ),
    "Экономика": (
        "рынок",
        "инвестиц",
        "маркетинг",
        "стартап",
        "бизнес",
        "финанс",
        "инфляци",
        "ввп",
        "экономик",
        "менеджмент",
        "капитал",
        "бюджет",
    ),
    "Психология": (
        "психолог",
        "фокусиров",
        "внимани",
        "концентрац",
        "мотиваци",
        "продуктивност",
        "памят",
        "мышлени",
        "стресс",
        "эмоци",
        "привычк",
        "прокрастинац",
        "когнитивн",
        "тайм-менеджмент",
        "тайм менеджмент",
    ),
}


def detect_subject_from_topic(topic: str) -> str:
    """Accurately detects academic discipline from topic name."""
    if not topic:
        return "Общее"
    low = topic.lower()
    words = set(re.findall(r"\b\w+\b", low))
    for subj, keywords in ACADEMIC_SUBJECT_KEYWORDS.items():
        for kw in keywords:
            if len(kw) <= 3:
                if kw in words:
                    return subj
            elif kw in low:
                return subj
    return "Общее"


def translit(text):
    tbl = {
        "а": "a",
        "б": "b",
        "в": "v",
        "г": "g",
        "д": "d",
        "е": "e",
        "ё": "yo",
        "ж": "zh",
        "з": "z",
        "и": "i",
        "й": "y",
        "к": "k",
        "л": "l",
        "м": "m",
        "н": "n",
        "о": "o",
        "п": "p",
        "р": "r",
        "с": "s",
        "т": "t",
        "у": "u",
        "ф": "f",
        "х": "kh",
        "ц": "ts",
        "ч": "ch",
        "ш": "sh",
        "щ": "shch",
        "ъ": "",
        "ы": "y",
        "ь": "",
        "э": "e",
        "ю": "yu",
        "я": "ya",
        " ": "_",
    }
    res = "".join(tbl.get(c, c) for c in text.lower())
    return re.sub(r"[^a-zA-Z0-9_]+", "", res)[:30].strip("_") or "konspekt"


class FlashcardSchema(BaseModel):
    q: str = Field(description="Вопрос для самопроверки")
    a: str = Field(description="Точный ответ на вопрос")


class StudyNoteSchema(BaseModel):
    title: str = Field(description="Название темы")
    subject: str = Field(description="Предмет")
    formulas: list[str] = Field(default_factory=list, description="Ключевые формулы или законы")
    summary: str = Field(description="Структурированный конспект в markdown")
    cards: list[FlashcardSchema] = Field(default_factory=list, description="Карточки самопроверки")


async def generate_deep_study_notes(
    topic: str, subject: str = "Общее", timeout: float = 12.0
) -> dict | None:
    """Uses FreeAIRouter with multi-provider fallback to generate rich academic study notes."""
    try:
        from app.ai_router import FreeAIRouter

        router = FreeAIRouter()
        if not router.get_providers():
            return None
        prompt = (
            f"Создай глубокий и понятный учебный конспект по теме: «{topic}» (предмет: {subject}).\n"
            "В summary обязательно включи:\n"
            "📌 Суть темы простыми словами\n"
            "📐 Главные законы и формулы (с расшифровкой величин)\n"
            "💡 Подводные камни и частые ошибки на экзаменах\n"
            "✍️ Пример типовой задачи или практического применения с подробным решением\n"
            "🎯 Чек-лист для самопроверки\n"
            "В cards добавь 3-5 полезных карточек для самопроверки (вопрос и ответ)."
        )
        res = await asyncio.wait_for(
            router.chat_structured(
                schema=StudyNoteSchema,
                prompt=prompt,
                system_prompt="Ты первоклассный преподаватель и методист. Объясняй доступно, структурно и интересно.",
            ),
            timeout=timeout,
        )
        return {
            "title": res.title,
            "subject": res.subject or subject,
            "formulas": res.formulas,
            "summary": res.summary,
            "cards": [{"q": c.q, "a": c.a} for c in res.cards],
        }
    except Exception:
        return None


def detect_handbook_tier(prompt_text: str) -> str:
    """Classifies user intent into adaptive handbook depth: express, comprehensive, master_book."""
    low = (prompt_text or "").lower()
    if any(k in low for k in ("экспресс", "кратко", "шпаргалк", "сжато", "минимум")):
        return "express"
    if any(
        k in low
        for k in (
            "мастер бук",
            "master book",
            "полный курс",
            "все темы",
            "большой конспект",
            "подробн",
            "тереңдетілген",
        )
    ):
        return "master_book"
    return "comprehensive"


def generate_fallback_super_handbook(
    topic: str, subject: str = "Общее", tier: str | None = None, lang: str | None = None
) -> SuperHandbookSchema:
    """Generates a rich, publication-grade academic handbook schema deterministically."""
    clean_topic = (topic or "Учебный материал").strip() or "Учебный материал"
    clean_lang = lang or detect_document_language(clean_topic)
    clean_lang = "ru" if str(clean_lang).lower().startswith("ru") else "kz"
    if subject in ("Общее", "", None):
        subject = detect_subject_from_topic(clean_topic)

    eff_tier = tier or detect_handbook_tier(clean_topic)
    tier_enum = (
        HandbookTier.EXPRESS
        if eff_tier == "express"
        else (HandbookTier.MASTER_BOOK if eff_tier == "master_book" else HandbookTier.COMPREHENSIVE)
    )
    est_pages = (
        8
        if tier_enum == HandbookTier.EXPRESS
        else (36 if tier_enum == HandbookTier.MASTER_BOOK else 16)
    )

    subj_cat = SubjectCategory.PHYSICS
    subj_str = subject.value if hasattr(subject, "value") else str(subject)
    for s_enum in SubjectCategory:
        if s_enum.value.lower() == subj_str.lower():
            subj_cat = s_enum
            break

    tags = [
        f"#{w}" for w in re.findall(r"\b[A-Za-zА-Яа-яӘәІіҢңҒғҮүҰұҚқӨөҺһ]{4,}\b", clean_topic)[:5]
    ]
    if not tags:
        tags = (
            [f"#{subj_cat.value}", "#Учебник", "#СОЧ", "#Подготовка"]
            if clean_lang == "ru"
            else [f"#{subj_cat.value}", "#Оқулық", "#ТЖБ", "#Дайындық"]
        )

    title_main = f"{subj_cat.value} 10: {clean_topic[0].upper() + clean_topic[1:]}"
    subtitle_main = (
        "1 четверть: учебное пособие и комплекс подготовки к СОЧ / ТЖБ"
        if clean_lang == "ru"
        else "1-тоқсан: қысқа оқулық және ТЖБ-ға (СОЧ) дайындық кешені"
    )

    if clean_lang == "ru":
        tips = [
            "Каждый раздел: цель обучения → научное определение → формулы с выводом → разобранные примеры (в формате СОЧ с критериями оценивания).",
            "Не заучивайте формулы механически, обязательно проверяйте размерности величин в системе СИ.",
            "Внимательно изучите блок типичных ошибок на экзамене, обратите внимание на знаки величин и условия применимости законов.",
            "Выполните итоговый тренировочный вариант СОЧ на время (80 мин) и сверьте решения со схемой выставления баллов.",
        ]
    else:
        tips = [
            "Әр бөлім: оқу мақсаты → анықтама мен ғылыми мағынасы → формула (қорытылуымен) → шешілген мысалдар (ТЖБ форматында, балл қою критерийлерімен).",
            "Формулаларды жаттап қана қоймай, өлшем бірліктерін ХБЖ (СИ) жүйесінде міндетті түрде тексеріңіз.",
            "Емтихандағы типтік қателіктер блогын мұқият оқып, таңбалар мен қолдану шарттарына мән беріңіз.",
            "Соңындағы ТЖБ нұсқасын уақытқа орындап (80 мин), шешулері мен бағалау кестесі бойынша өзіңізді тексеріңіз.",
        ]

    # Subject-specific configurations
    if subj_cat == SubjectCategory.PHYSICS:
        code1, code2 = "10.1.1.1", "10.1.1.2"
        f1_latex = r"v(t) = v_0 + at"
        f2_latex = r"s(t) = v_0 t + \frac{at^2}{2}"
        f3_latex = r"v^2 - v_0^2 = 2as"
        if clean_lang == "ru":
            formulas_sec1 = [
                FormulaItem(
                    name="Уравнение скорости",
                    latex=f1_latex,
                    explanation="Зависимость мгновенной скорости от времени при равноускоренном движении.",
                    variables=[
                        FormulaVariable(
                            symbol="v",
                            name_kz="соңғы жылдамдық",
                            name_ru="конечная скорость",
                            unit="м/с",
                        ),
                        FormulaVariable(
                            symbol="v_0",
                            name_kz="бастапқы жылдамдық",
                            name_ru="начальная скорость",
                            unit="м/с",
                        ),
                        FormulaVariable(
                            symbol="a", name_kz="үдеу", name_ru="ускорение", unit="м/с²"
                        ),
                        FormulaVariable(symbol="t", name_kz="уақыт", name_ru="время", unit="с"),
                    ],
                    derivation_note="Выводится непосредственно из определения ускорения a = (v - v₀)/t.",
                ),
                FormulaItem(
                    name="Уравнение перемещения",
                    latex=f2_latex,
                    explanation="Модуль перемещения тела при прямолинейном равнопеременном движении.",
                    variables=[
                        FormulaVariable(
                            symbol="s", name_kz="орын ауыстыру", name_ru="перемещение", unit="м"
                        ),
                        FormulaVariable(
                            symbol="t",
                            name_kz="уақыт аралығы",
                            name_ru="промежуток времени",
                            unit="с",
                        ),
                    ],
                    derivation_note="Геометрически определяется через площадь трапеции под графиком v(t).",
                ),
            ]
            laws_sec1 = [
                "При прямолинейном равноускоренном движении ускорение постоянно: a = const.",
                "При свободном падении вблизи поверхности Земли ускорение g ≈ 9.8 м/с² направлено вертикально вниз.",
            ]
            pitfalls_sec1 = [
                "Игнорирование знака проекции ускорения при торможении: если скорость уменьшается, проекция ускорения отрицательна (a < 0)!",
                "Путаница между перемещением (вектор) и пройденным путем (скаляр): при изменении направления движения путь больше модуля перемещения.",
            ]
            example1 = WorkedExample(
                example_id="Ex 1.1",
                title="Расчет времени торможения и пути",
                problem_statement=(
                    "Автомобиль, двигавшийся со скоростью 72 км/ч, начал тормозить с постоянным ускорением и остановился за 4 с. "
                    "Определите ускорение автомобиля и его тормозной путь."
                ),
                solution_steps=[
                    SolutionStep(
                        step_number=1,
                        description="Перевод начальной скорости в систему СИ: 72 км/ч = 72 / 3.6 = 20 м/с.",
                        formula_latex=r"v_0 = 20\text{ м/с},\quad v = 0\text{ м/с}",
                        allocated_marks=1,
                        grading_descriptor="Корректный перевод величин в систему СИ",
                    ),
                    SolutionStep(
                        step_number=2,
                        description="Применение формулы ускорения: a = (v - v₀) / t = (0 - 20) / 4 = -5 м/с².",
                        formula_latex=r"a = \frac{v - v_0}{t} = -5\text{ м/с}^2",
                        allocated_marks=1,
                        grading_descriptor="Правильно применена формула и вычислено ускорение",
                    ),
                    SolutionStep(
                        step_number=3,
                        description="Вычисление тормозного пути: s = v₀t + at²/2 = 20·4 + (-5)·16/2 = 80 - 40 = 40 м.",
                        formula_latex=r"s = v_0 t + \frac{at^2}{2} = 40\text{ м}",
                        allocated_marks=1,
                        grading_descriptor="Рассчитано перемещение с учетом знака ускорения",
                    ),
                ],
                final_answer="Ускорение a = -5 м/с², тормозной путь s = 40 м.",
                total_marks=3,
                pitfall_warning="Без учета знака ускорения тормозной путь ошибочно получается равным 120 м!",
            )
        else:
            formulas_sec1 = [
                FormulaItem(
                    name="Жылдамдық теңдеуі",
                    latex=f1_latex,
                    explanation="Уақытқа байланысты лездік жылдамдықты анықтау өрнегі.",
                    variables=[
                        FormulaVariable(symbol="v", name_kz="соңғы жылдамдық", unit="м/с"),
                        FormulaVariable(symbol="v_0", name_kz="бастапқы жылдамдық", unit="м/с"),
                        FormulaVariable(symbol="a", name_kz="үдеу", unit="м/с²"),
                        FormulaVariable(symbol="t", name_kz="уақыт", unit="с"),
                    ],
                    derivation_note="Үдеу анықтамасы a = (v - v₀)/t өрнегінен тікелей қорытылады.",
                ),
                FormulaItem(
                    name="Орын ауыстыру теңдеуі",
                    latex=f2_latex,
                    explanation="Бастапқы жылдамдықты теңайнымалы қозғалыстағы орын ауыстыру модулі.",
                    variables=[
                        FormulaVariable(symbol="s", name_kz="орын ауыстыру", unit="м"),
                        FormulaVariable(symbol="t", name_kz="уақыт аралығы", unit="с"),
                    ],
                    derivation_note="v(t) графигінің астындағы трапеция ауданы арқылы табылады.",
                ),
            ]
            laws_sec1 = [
                "Түзусызықты теңайнымалы қозғалыста үдеу тұрақты векторлық шама: a = const.",
                "Еркін түсу кезіндегі үдеу Жер бетіне жақын маңда g ≈ 9.8 м/с² тең және тік төмен бағытталады.",
            ]
            pitfalls_sec1 = [
                "Тежелу кезінде үдеу проекциясының таңбасын ескермеу: егер жылдамдық азайса, a < 0 таңбаланады!",
                "Орын ауыстыру (вектор) мен жолды (скаляр) шатастыру: дене кері қозғалғанда орын ауыстыру жолдан кіші болады.",
            ]
            example1 = WorkedExample(
                example_id="Ex 1.1",
                title="Тежелу уақыты мен орын ауыстыруды есептеу",
                problem_statement=(
                    "Бастапқы жылдамдығы 72 км/сағ автомобиль тежеліп, 4 с ішінде тоқтады. "
                    "Автомобильдің тежелу үдеуі мен тоқтағанға дейінгі жүрген жолын анықтаңыз."
                ),
                solution_steps=[
                    SolutionStep(
                        step_number=1,
                        description="Бастапқы жылдамдықты ХБЖ (СИ) жүйесіне айналдыру: 72 км/сағ = 72 / 3.6 = 20 м/с.",
                        formula_latex=r"v_0 = 20\text{ м/с},\quad v = 0\text{ м/с}",
                        allocated_marks=1,
                        grading_descriptor="ХБЖ жүйесіне дұрыс аударды",
                    ),
                    SolutionStep(
                        step_number=2,
                        description="Үдеуді табу формуласын қолдану: a = (v - v₀) / t = (0 - 20) / 4 = -5 м/с².",
                        formula_latex=r"a = \frac{v - v_0}{t} = -5\text{ м/с}^2",
                        allocated_marks=1,
                        grading_descriptor="Үдеу формуласын қолданып мәнін тапты",
                    ),
                    SolutionStep(
                        step_number=3,
                        description="Орын ауыстыруды есептеу: s = v₀t + at²/2 = 20·4 + (-5)·16/2 = 80 - 40 = 40 м.",
                        formula_latex=r"s = v_0 t + \frac{at^2}{2} = 40\text{ м}",
                        allocated_marks=1,
                        grading_descriptor="Орын ауыстыру формуласын қолданып нәтижесін есептеді",
                    ),
                ],
                final_answer="Үдеуі a = -5 м/с², тежелу жолы s = 40 м.",
                total_marks=3,
                pitfall_warning="Үдеудің теріс таңбасын ескермеу тежелу жолының 120 м болып қате шығуына әкеледі!",
            )
        glossary_items = [
            TrilingualTerm(
                kz="Жылдамдық",
                ru="Скорость",
                en="Velocity / Speed",
                definition="Дененің қозғалу шапшаңдығы",
            ),
            TrilingualTerm(
                kz="Үдеу",
                ru="Ускорение",
                en="Acceleration",
                definition="Жылдамдықтың өзгеру шапшаңдығы",
            ),
            TrilingualTerm(
                kz="Орын ауыстыру",
                ru="Перемещение",
                en="Displacement",
                definition="Бастапқы және соңғы орынды қосатын вектор",
            ),
            TrilingualTerm(
                kz="Траектория",
                ru="Траектория",
                en="Trajectory",
                definition="Дененің қозғалыс кезінде қалдырған сызығы",
            ),
            TrilingualTerm(
                kz="Инерция",
                ru="Инерция",
                en="Inertia",
                definition="Дененің тыныштық күйін немесе жылдамдығын сақтау қасиеті",
            ),
        ]
        cheat_sheet = formulas_sec1 + [
            FormulaItem(
                name="Уақытсыз орын ауыстыру формуласы",
                latex=f3_latex,
                explanation="Уақыт белгісіз болған жағдайдағы жылдамдық пен қашықтық байланысы.",
            )
        ]
    elif subj_cat == SubjectCategory.BIOLOGY:
        code1, code2 = "10.4.1.1", "10.4.1.2"
        if clean_lang == "ru":
            formulas_sec1 = [
                FormulaItem(
                    name="Суммарное уравнение фотосинтеза",
                    latex=r"6\text{CO}_2 + 6\text{H}_2\text{O} + h\nu \to \text{C}_6\text{H}_{12}\text{O}_6 + 6\text{O}_2",
                    explanation="Преобразование энергии солнечного света в химическую энергию органических веществ.",
                ),
                FormulaItem(
                    name="Энергетическое уравнение гидролиза АТФ",
                    latex=r"\text{АТФ} + \text{H}_2\text{O} \rightleftharpoons \text{АДФ} + \text{Ф}_i + 40\text{ кДж/моль}",
                    explanation="Выделение энергии при разрыве макроэргической связи.",
                ),
            ]
            laws_sec1 = [
                "Первичная структура белка полностью предопределяет его пространственную конформацию и биологическую функцию.",
                "Ферменты как биологические катализаторы снижают энергию активации химических реакций.",
            ]
            pitfalls_sec1 = [
                "Путаница между денатурацией и ренатурацией: при разрушении первичной структуры денатурация необратима!",
                "Забывание того, что при образовании пептидной связи взаимодействуют амино- (-NH₂) и карбоксильная (-COOH) группы.",
            ]
            example1 = WorkedExample(
                example_id="Ex 1.1",
                title="Расчет пептидных связей и молекулярной массы",
                problem_statement=(
                    "Сколько пептидных связей образуется в полипептидной цепи, состоящей из 120 аминокислот? "
                    "Определите количество молекул воды, выделяющихся при синтезе данного полипептида."
                ),
                solution_steps=[
                    SolutionStep(
                        step_number=1,
                        description="Формула числа связей в линейном полипептиде: для n аминокислот число связей равно (n - 1).",
                        formula_latex=r"N_{\text{связей}} = n - 1 = 120 - 1 = 119",
                        allocated_marks=1,
                        grading_descriptor="Выбрана правильная формула расчета связей",
                    ),
                    SolutionStep(
                        step_number=2,
                        description="Обоснование выделения молекул воды: при образовании каждой связи выделяется одна молекула H₂O.",
                        formula_latex=r"N(\text{H}_2\text{O}) = N_{\text{связей}} = 119",
                        allocated_marks=1,
                        grading_descriptor="Верно рассчитано количество молекул воды",
                    ),
                ],
                final_answer="Образуется 119 пептидных связей и выделяется 119 молекул H₂O.",
                total_marks=2,
                pitfall_warning="Считать количество связей равным количеству аминокислот (120) — грубая ошибка!",
            )
        else:
            formulas_sec1 = [
                FormulaItem(
                    name="Фотосинтездің жиынтық теңдеуі",
                    latex=r"6\text{CO}_2 + 6\text{H}_2\text{O} + h\nu \to \text{C}_6\text{H}_{12}\text{O}_6 + 6\text{O}_2",
                    explanation="Күн сәулесі энергиясының органикалық заттардың химиялық байланыстарына айналуы.",
                ),
                FormulaItem(
                    name="АТФ гидролизінің энергетикалық теңдеуі",
                    latex=r"\text{АТФ} + \text{H}_2\text{O} \rightleftharpoons \text{АДФ} + \text{Ф}_i + 40\text{ кДж/моль}",
                    explanation="Макроэргиялық байланыстың үзілуі кезінде энергияның бөлінуі.",
                ),
            ]
            laws_sec1 = [
                "Нәруыздың бірінші реттік құрылымы оның кеңістіктік пішіні мен биологиялық қызметін толық айқындайды.",
                "Ферменттер биологиялық катализаторлар ретінде химиялық реакцияның активтену энергиясын төмендетеді.",
            ]
            pitfalls_sec1 = [
                "Денатурация мен ренатурацияны шатастыру: бірінші реттік құрылым бұзылса, қайтымсыз денатурация жүреді!",
                "Пептидтік байланыс түзілуінде амин (-NH₂) мен карбоксил (-COOH) топтарының әрекеттесетінін ұмыту.",
            ]
            example1 = WorkedExample(
                example_id="Ex 1.1",
                title="Пептидтік байланыстар мен молекулалық массаны есептеу",
                problem_statement=(
                    "Құрамы 120 аминқышқылынан тұратын полипептидтік тізбекте неше пептидтік байланыс түзіледі? "
                    "Полипептид синтезі кезінде бөлінетін су молекулаларының санын анықтаңыз."
                ),
                solution_steps=[
                    SolutionStep(
                        step_number=1,
                        description="Полипептидтегі байланыстар формуласын жазу: n аминқышқылы үшін пептидтік байланыс саны (n - 1).",
                        formula_latex=r"N_{\text{байланыс}} = n - 1 = 120 - 1 = 119",
                        allocated_marks=1,
                        grading_descriptor="Байланыстар формуласын дұрыс таңдады",
                    ),
                    SolutionStep(
                        step_number=2,
                        description="Әрбір пептидтік байланыс түзілгенде бір молекула су бөлінетінін негіздеу.",
                        formula_latex=r"N(\text{H}_2\text{O}) = N_{\text{байланыс}} = 119",
                        allocated_marks=1,
                        grading_descriptor="Бөлінген су молекулаларының санын есептеді",
                    ),
                ],
                final_answer="119 пептидтік байланыс түзіледі және 119 молекула H₂O бөлінеді.",
                total_marks=2,
                pitfall_warning="Аминқышқылдар санына тең деп 120 деп алу өрескел қате болып саналады!",
            )
        glossary_items = [
            TrilingualTerm(
                kz="Нәруыз",
                ru="Белок",
                en="Protein",
                definition="Аминқышқылдарынан құралған жоғары молекулалы биополимер",
            ),
            TrilingualTerm(
                kz="Фермент", ru="Фермент", en="Enzyme", definition="Биологиялық катализатор"
            ),
            TrilingualTerm(
                kz="Аминқышқылы", ru="Аминокислота", en="Amino acid", definition="Нәруыз мономері"
            ),
            TrilingualTerm(
                kz="Субстрат",
                ru="Субстрат",
                en="Substrate",
                definition="Ферментпен байланысатын зат",
            ),
            TrilingualTerm(
                kz="Денатурация",
                ru="Денатурация",
                en="Denaturation",
                definition="Нәруыздың табиғи пішінінің бұзылуы",
            ),
        ]
        cheat_sheet = formulas_sec1
    elif subj_cat == SubjectCategory.MATHEMATICS:
        code1, code2 = "10.2.1.1", "10.2.1.2"
        if clean_lang == "ru":
            formulas_sec1 = [
                FormulaItem(
                    name="Свойство обратной функции",
                    latex=r"f(f^{-1}(x)) = x,\quad f^{-1}(f(x)) = x",
                    explanation="Графики функции и её обратной взаимно симметричны относительно прямой y = x.",
                ),
                FormulaItem(
                    name="Предел функции (Теорема о пределах)",
                    latex=r"\lim_{x \to a} [f(x) \pm g(x)] = \lim_{x \to a} f(x) \pm \lim_{x \to a} g(x)",
                    explanation="Основные свойства пределов суммы, разности и произведения функций.",
                ),
            ]
            laws_sec1 = [
                "Для существования обратной функции необходимо и достаточно, чтобы исходная функция была строго монотонной.",
                "Две прямые в пространстве называются параллельными, если они лежат в одной плоскости и не пересекаются.",
            ]
            pitfalls_sec1 = [
                "Забывание того, что при нахождении обратной функции область определения и область значений меняются местами!",
                "Путаница между скрещивающимися и параллельными прямыми в стереометрии.",
            ]
            example1 = WorkedExample(
                example_id="Ex 1.1",
                title="Нахождение обратной функции",
                problem_statement="Для функции y = 3x - 5 найдите обратную функцию и укажите её область определения.",
                solution_steps=[
                    SolutionStep(
                        step_number=1,
                        description="Выразить переменную x через y: 3x = y + 5 => x = (y + 5) / 3.",
                        formula_latex=r"x = \frac{y + 5}{3}",
                        allocated_marks=1,
                        grading_descriptor="Корректно выражена переменная x",
                    ),
                    SolutionStep(
                        step_number=2,
                        description="Заменить обозначения переменных: y = (x + 5) / 3.",
                        formula_latex=r"f^{-1}(x) = \frac{x + 5}{3}",
                        allocated_marks=1,
                        grading_descriptor="Правильно записана формула обратной функции",
                    ),
                ],
                final_answer="f⁻¹(x) = (x + 5) / 3, область определения: x ∈ (-∞; +∞).",
                total_marks=2,
                pitfall_warning="Ошибки в знаках при делении на коэффициент.",
            )
        else:
            formulas_sec1 = [
                FormulaItem(
                    name="Кері функцияның анықтамалық қасиеті",
                    latex=r"f(f^{-1}(x)) = x,\quad f^{-1}(f(x)) = x",
                    explanation="Функцияның графигі мен оның кері функциясы y = x түзуіне қарағанда симметриялы.",
                ),
                FormulaItem(
                    name="Функцияның шегі (Шектер теоремасы)",
                    latex=r"\lim_{x \to a} [f(x) \pm g(x)] = \lim_{x \to a} f(x) \pm \lim_{x \to a} g(x)",
                    explanation="Шектердің қосындысы мен көбейтіндісіне қатысты негізгі қасиеттер.",
                ),
            ]
            laws_sec1 = [
                "Функцияның кері функциясы бар болуы үшін оның монотонды (тек өспелі немесе тек кемімелі) болуы қажет.",
                "Кеңістіктегі екі түзу параллель болады, егер олар бір жазықтықта жатып, қиылыспаса.",
            ]
            pitfalls_sec1 = [
                "Кері функцияны табу кезінде анықталу облысы (D) мен мәндер жиынының (E) орын ауыстыратынын ұмыту!",
                "Стереометрияда айқас түзулер мен параллель түзулерді шатастыру.",
            ]
            example1 = WorkedExample(
                example_id="Ex 1.1",
                title="Кері функцияны табу",
                problem_statement="y = 3x - 5 функциясы үшін кері функцияны табыңыз және оның анықталу облысын көрсетіңіз.",
                solution_steps=[
                    SolutionStep(
                        step_number=1,
                        description="Теңдеудегі x айнымалысын y арқылы өрнектеу: 3x = y + 5 => x = (y + 5) / 3.",
                        formula_latex=r"x = \frac{y + 5}{3}",
                        allocated_marks=1,
                        grading_descriptor="x айнымалысын дұрыс өрнектеді",
                    ),
                    SolutionStep(
                        step_number=2,
                        description="Айнымалылардың белгіленуін ауыстыру: y = (x + 5) / 3.",
                        formula_latex=r"f^{-1}(x) = \frac{x + 5}{3}",
                        allocated_marks=1,
                        grading_descriptor="Кері функцияны дұрыс жазды",
                    ),
                ],
                final_answer="f⁻¹(x) = (x + 5) / 3, анықталу облысы: x ∈ (-∞; +∞).",
                total_marks=2,
                pitfall_warning="Коэффициентке бөлу кезінде таңбаны қате жазу.",
            )
        glossary_items = [
            TrilingualTerm(
                kz="Функция",
                ru="Функция",
                en="Function",
                definition="Бір шаманың екінші шамаға бірмәнді тәуелділігі",
            ),
            TrilingualTerm(
                kz="Анықталу облысы",
                ru="Область определения",
                en="Domain",
                definition="Тәуелсіз айнымалының қабылдай алатын мәндері",
            ),
            TrilingualTerm(
                kz="Мәндер жиыны",
                ru="Область значений",
                en="Range",
                definition="Функцияның барлық мәндер жиыны",
            ),
            TrilingualTerm(
                kz="Айқас түзулер",
                ru="Скрещивающиеся прямые",
                en="Skew lines",
                definition="Бір жазықтықта жатпайтын түзулер",
            ),
        ]
        cheat_sheet = formulas_sec1
    else:
        # General / Humanities / Other disciplines
        code1, code2 = "10.1.1.1", "10.1.1.2"
        formulas_sec1 = [
            FormulaItem(
                name="Фейнманның білім сапасы индексі",
                latex=r"I_k = \frac{\text{Түсінік} \times \text{Қолдану}}{\text{Жаттау}}",
                explanation="Концептуалды білімнің тереңдігін сипаттайтын әдістемелік көрсеткіш.",
            )
        ]
        laws_sec1 = [
            "Түсіндіру заңы: Егер сіз тақырыпты 10 жасар балаға қарапайым тілмен түсіндіре алмасаңыз, сіз оны толық түсінбегенсіз.",
            "Интервалды қайталау: 1-күн, 3-күн, 7-күн аралығында қайталау ұзақ мерзімді есте сақтауды 85%-ға арттырады.",
        ]
        pitfalls_sec1 = [
            "Иллюзия компетентности: Тек конспектіні қайта-қайта оқу жеткіліксіз, кітапты жауып өзіңізге сұрақ қою қажет!",
            "Терминдерді контекстсіз жаттау нақты емтиханда шатасуға алып келеді.",
        ]
        example1 = WorkedExample(
            example_id="Ex 1.1",
            title="Типтік мысал: Тақырыпты Фейнман әдісімен талдау",
            problem_statement="Оқушы күрделі ұғымды 3 минутта негізгі тезистер мен нақты өмірлік мысал арқылы сипаттауы керек.",
            solution_steps=[
                SolutionStep(
                    step_number=1,
                    description="Тақырыптың өзегін анықтау және артық ғылыми сөздерді алып тастау.",
                    formula_latex="",
                    allocated_marks=1,
                    grading_descriptor="Негізгі идеяны анықтады",
                ),
                SolutionStep(
                    step_number=2,
                    description="Тұрмыстық немесе практикалық аналогия құрастыру.",
                    formula_latex="",
                    allocated_marks=1,
                    grading_descriptor="Аналогия құрастырды",
                ),
            ],
            final_answer="Тақырып қарапайым аналогиямен дәлелденді.",
            total_marks=2,
            pitfall_warning="Құрғақ рефераттық тілді қолдану.",
        )
        glossary_items = [
            TrilingualTerm(
                kz="Талдау", ru="Анализ", en="Analysis", definition="Құрылымдық зерттеу"
            ),
            TrilingualTerm(
                kz="Синтез", ru="Синтез", en="Synthesis", definition="Біртұтас жүйеге біріктіру"
            ),
            TrilingualTerm(
                kz="Тұжырым", ru="Вывод", en="Conclusion", definition="Логикалық қорытынды"
            ),
        ]
        cheat_sheet = formulas_sec1

    if clean_lang == "ru":
        sec1_title = f"{clean_topic}: теоретические основы и ключевые понятия"
        sec1_defs = [
            {
                "term": clean_topic,
                "definition": f"Комплекс фундаментальных теоретических и прикладных закономерностей по теме «{clean_topic}».",
            },
            {
                "term": "Основная физическая величина",
                "definition": "Количественная характеристика, выраженная в единицах Международной системы единиц (СИ).",
            },
        ]
        sec1_theory = (
            f"По теме «{clean_topic}» необходимо глубоко освоить научную сущность изучаемого явления, условия его протекания и математический аппарат.\n\n"
            "Ключевые аспекты:\n"
            "• Причинно-следственные связи и условия протекания процессов.\n"
            "• Аналитические соотношения между ключевыми величинами.\n"
            "• Экспериментальные подтверждения и практическое применение в науке и технике."
        )
        sec1_checks = [
            ExpressCheckQuestion(
                question=f"В чем заключается теоретический смысл темы «{clean_topic}»?",
                correct_answer="Главная закономерность и количественное соотношение параметров системы.",
                hint="См. определение в начале раздела.",
            ),
            ExpressCheckQuestion(
                question="Какая ошибка наиболее часто допускается при вычислениях?",
                correct_answer="Ошибки в знаках выражений или некорректное применение базовых формул.",
                hint="См. блок типичных ошибок на экзамене.",
            ),
        ]

        sec2_title = f"{clean_topic}: разбор типовых задач и углубленный анализ"
        sec2_defs = [
            {
                "term": "Границы применимости",
                "definition": "Математические условия справедливости законов и соотношений.",
            }
        ]
        sec2_theory = (
            "Экзаменационные задания включают расчетные контекстные задачи и графический анализ зависимостей.\n\n"
            "Необходимо уметь извлекать начальные параметры из графиков и последовательно строить аналитическое решение."
        )
        sec2_laws = [
            "При графическом анализе всегда проверяйте масштаб осей и характерные точки функции."
        ]
        sec2_pitfalls = ["Ошибки в определении промежутков и значений функции при анализе графика."]
        sec2_checks = [
            ExpressCheckQuestion(
                question="Как определить искомую величину по графику зависимости?",
                correct_answer="Через тангенс угла наклона касательной либо через площадь под кривой.",
                hint="Сопоставьте формулу с типом графика.",
            )
        ]
    else:
        sec1_title = f"{clean_topic} негізгі ұғымдары мен заңдары"
        sec1_defs = [
            {
                "term": clean_topic,
                "definition": f"Берілген «{clean_topic}» бағыты бойынша зерттелетін іргелі теориялық және қолданбалы заңдылықтар кешені.",
            },
            {
                "term": "Негізгі өлшем бірлігі мен шама",
                "definition": "Халықаралық бірліктер жүйесіндегі (ХБЖ) қабылданған физикалық/математикалық сандық сипаттамасы.",
            },
        ]
        sec1_theory = (
            f"«{clean_topic}» тақырыбы бойынша оқушылар құбылыстың мәнін, оның жүру шарттары мен заңдарын "
            "жүйелі түрде меңгеруі тиіс.\n\n"
            "Негізгі аспектілер:\n"
            "• Құбылыстың пайда болу себептері мен негізгі шарттары.\n"
            "• Сандық және сапалық көрсеткіштер арасындағы аналитикалық байланыс.\n"
            "• Тәжірибелік дәлелдеулер және технологиялық/тұрмыстық қолданылуы."
        )
        sec1_checks = [
            ExpressCheckQuestion(
                question=f"«{clean_topic}» тақырыбының негізгі анықтамасы мен мағынасы қандай?",
                correct_answer="Тақырыптың өзегін сипаттайтын басты заңдылық пен сандық қатынас.",
                hint="Бөлімнің 1-анықтамасын қараңыз.",
            ),
            ExpressCheckQuestion(
                question="Есептеу жүргізгенде қандай ең жиі қателік орын алады?",
                correct_answer="Өлшем бірліктерін ХБЖ-ға айналдырмау немесе таңбаны қате таңдау.",
                hint="«Жиі қате» блогындағы нұсқауды ескеріңіз.",
            ),
        ]

        sec2_title = f"{clean_topic} бойынша есептер мен тереңдетілген талдау"
        sec2_defs = [
            {
                "term": "Қолдану шекаралары",
                "definition": "Формулалар мен заңдардың математикалық және табиғи орындалу шарттары.",
            }
        ]
        sec2_theory = (
            "Емтихан тапсырмаларында күрделі мәнмәтіндік сұрақтар мен графиктік интерпретация беріледі.\n\n"
            "Оқушы берілген деректерді талдап, графиктерден бастапқы шамаларды анықтауы қажет."
        )
        sec2_laws = [
            "Графиктік талдауда осьтердің масштабтары мен өлшем бірліктерін мұқият тексеріңіз."
        ]
        sec2_pitfalls = [
            "График астындағы ауданды табуда геометриялық фигураның ауданын қате есептеу."
        ]
        sec2_checks = [
            ExpressCheckQuestion(
                question="Графиктен шаманың мәні қалай табылады?",
                correct_answer="Тәуелділік қисығының тангенсі немесе фигура ауданы арқылы.",
                hint="Формула мен график түрін байланыстырыңыз.",
            )
        ]

    section1 = HandbookSection(
        section_number="1",
        objective_code=code1,
        title=sec1_title,
        definitions=sec1_defs,
        theory_text_md=sec1_theory,
        formulas=formulas_sec1,
        key_laws_and_rules=laws_sec1,
        pitfalls_and_traps=pitfalls_sec1,
        worked_examples=[example1],
        self_check_questions=sec1_checks,
    )

    section2 = HandbookSection(
        section_number="2",
        objective_code=code2,
        title=sec2_title,
        definitions=sec2_defs,
        theory_text_md=sec2_theory,
        formulas=formulas_sec1[:1],
        key_laws_and_rules=sec2_laws,
        pitfalls_and_traps=sec2_pitfalls,
        worked_examples=[example1],
        self_check_questions=sec2_checks,
    )

    if clean_lang == "ru":
        spec_map = [
            ExamSpecItem(
                objective_code=code1,
                description_kz=f"«{clean_topic}» ұғымының ғылыми мәнін түсіну",
                description_ru=f"Понимание сущности темы «{clean_topic}» и формулирование определений",
                cognitive_level="Знание и понимание",
                question_ref="№1, №2",
                section_ref="Раздел 1",
                max_points=2,
            ),
            ExamSpecItem(
                objective_code=code2,
                description_kz=f"«{clean_topic}» бойынша есептерді шешу",
                description_ru=f"Применение законов и решение экзаменационных задач по теме «{clean_topic}»",
                cognitive_level="Применение и анализ",
                question_ref="№3 (a, b)",
                section_ref="Раздел 2",
                max_points=4,
            ),
        ]
        simulator = ExamSimulator(
            exam_title=f"Тренировочный вариант СОЧ по теме «{clean_topic}» (35 баллов, 80 мин)",
            duration_minutes=80,
            total_marks=35,
            passing_score=20,
            section_a_mcq=[
                MultipleChoiceQuestion(
                    number=1,
                    objective_code=code1,
                    text=f"Какое из следующих утверждений точно описывает сущность темы «{clean_topic}»?",
                    options={
                        "A": "Фундаментальная взаимосвязь параметров исследуемой системы",
                        "B": "Замкнутая система без каких-либо энергетических изменений",
                        "C": "Процесс, протекающий исключительно в идеализированных условиях",
                        "D": "Постоянная величина, не имеющая единицы измерения",
                    },
                    correct_option="A",
                    explanation="Данное утверждение отражает физический/математический смысл изучаемого явления.",
                    mark=1,
                ),
                MultipleChoiceQuestion(
                    number=2,
                    objective_code=code1,
                    text="Укажите правильную единицу измерения величины в Международной системе единиц (СИ):",
                    options={
                        "A": "Основная производная единица СИ",
                        "B": "Внесистемная единица",
                        "C": "Градусы Цельсия",
                        "D": "Минуты",
                    },
                    correct_option="A",
                    explanation="В расчетах по стандарту применяются строгие аналитические правила.",
                    mark=1,
                ),
            ],
            section_b_structured=[
                StructuredQuestion(
                    number=3,
                    objective_code=code2,
                    context_text=f"В ходе исследования явления «{clean_topic}» были получены экспериментальные данные.",
                    sub_questions=[
                        SubQuestion(
                            sub_label="a)",
                            text="Запишите расчетную аналитическую формулу и укажите входящие величины.",
                            allocated_marks=1,
                            criteria=["Формула записана верно"],
                            model_answer="Записано базовое уравнение и определены ключевые величины.",
                        ),
                        SubQuestion(
                            sub_label="b)",
                            text="Выполните вычисления и сформулируйте итоговый вывод.",
                            allocated_marks=2,
                            criteria=[
                                "Вычисления выполнены корректно",
                                "Сформулирован обоснованный вывод",
                            ],
                            model_answer="Произведен строгий аналитический расчет и получен обоснованный ответ.",
                        ),
                    ],
                    total_marks=3,
                )
            ],
        )
    else:
        spec_map = [
            ExamSpecItem(
                objective_code=code1,
                description_kz=f"«{clean_topic}» ұғымының ғылыми мәнін түсіну және анықтамасын тұжырымдау",
                description_ru=f"Понимание сущности темы «{clean_topic}»",
                cognitive_level="Білу және түсіну",
                question_ref="№1, №2",
                section_ref="Бөлім 1",
                max_points=2,
            ),
            ExamSpecItem(
                objective_code=code2,
                description_kz=f"«{clean_topic}» бойынша есептерді шешу және заңдарды қолдану",
                description_ru=f"Применение законов и решение задач по теме «{clean_topic}»",
                cognitive_level="Қолдану және талдау",
                question_ref="№3 (a, b)",
                section_ref="Бөлім 2",
                max_points=4,
            ),
        ]
        simulator = ExamSimulator(
            exam_title=f"«{clean_topic}» бойынша 1-тоқсандық ТЖБ бақылау нұсқасы (35 балл, 80 мин)",
            duration_minutes=80,
            total_marks=35,
            passing_score=20,
            section_a_mcq=[
                MultipleChoiceQuestion(
                    number=1,
                    objective_code=code1,
                    text=f"Төмендегілердің қайсысы «{clean_topic}» ұғымына сәйкес келеді?",
                    options={
                        "A": "Шаманың өзгеруін сипаттайтын дұрыс қатынас",
                        "B": "Ешқандай өзгеріс болмайтын тұйық жүйе",
                        "C": "Тек қана вакуумде жүретін процесс",
                        "D": "Өлшем бірлігі жоқ тұрақты сан",
                    },
                    correct_option="A",
                    explanation="Бұл анықтама құбылыстың негізгі мағынасын дәл сипаттайды.",
                    mark=1,
                ),
                MultipleChoiceQuestion(
                    number=2,
                    objective_code=code1,
                    text="Берілген тақырып бойынша дұрыс тұжырымды көрсетіңіз:",
                    options={
                        "A": "Негізгі қабылданған аналитикалық ереже",
                        "B": "Ешқандай өзгеріс болмайтын тұйық жүйе",
                        "C": "Тек қана вакуумде жүретін процесс",
                        "D": "Анықталмаған тұрақты сан",
                    },
                    correct_option="A",
                    explanation="Стандарт бойынша негізгі қасиет қолданылады.",
                    mark=1,
                ),
            ],
            section_b_structured=[
                StructuredQuestion(
                    number=3,
                    objective_code=code2,
                    context_text=f"«{clean_topic}» тақырыбы бойынша есептеу тапсырмасы берілген.",
                    sub_questions=[
                        SubQuestion(
                            sub_label="a)",
                            text="Қажетті бастапқы формуланы жазып, шамаларды көрсетіңіз.",
                            allocated_marks=1,
                            criteria=["Формуланы қатесіз жазды"],
                            model_answer="Негізгі теңдеу жазылып, қатынастар анықталды.",
                        ),
                        SubQuestion(
                            sub_label="b)",
                            text="Есептеу жүргізіп, соңғы қорытындыны жазыңыз.",
                            allocated_marks=2,
                            criteria=["Есептеуді дұрыс жүргізді", "Қорытынды жазды"],
                            model_answer="Аналитикалық түрде есептеліп, нақты жауап алынды.",
                        ),
                    ],
                    total_marks=3,
                )
            ],
        )

    meta_exam_type = "СОЧ (ТЖБ)" if clean_lang == "ru" else "ТЖБ (СОЧ)"
    meta_standard = (
        "Государственный стандарт Минпросвещения РК (профиль НИШ / БИЛ)"
        if clean_lang == "ru"
        else "ҚР Оқу-ағарту министрлігінің мемлекеттік стандарты (НЗМ / БИЛ бейіні)"
    )

    return SuperHandbookSchema(
        metadata=HandbookMetadata(
            title=title_main,
            subtitle=subtitle_main,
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
        sections=[section1, section2],
        exam_simulator=simulator,
        formula_cheat_sheet=cheat_sheet,
        trilingual_glossary=glossary_items,
    )


async def generate_deep_super_handbook(
    topic: str,
    subject: str = "Общее",
    tier: str | None = None,
    timeout: float = 14.0,
    lang: str | None = None,
) -> SuperHandbookSchema:
    """Uses FreeAIRouter with fallback to generate a complete publishing-grade SuperHandbookSchema."""
    clean_topic = (topic or "Учебный материал").strip() or "Учебный материал"
    if subject in ("Общее", "", None):
        subject = detect_subject_from_topic(clean_topic)

    eff_tier = tier or detect_handbook_tier(clean_topic)
    doc_lang = lang or detect_document_language(clean_topic)
    clean_lang = "ru" if str(doc_lang).lower().startswith("ru") else "kz"

    import os

    if os.getenv("KNOWLY_OFFLINE") != "1":
        try:
            from app.ai_router import FreeAIRouter

            router = FreeAIRouter()
            if router.get_providers():
                if clean_lang == "ru":
                    prompt = (
                        f"Создай структурированное академическое пособие (учебник / СОЧ конспект) "
                        f"уровня «{eff_tier}» по теме: «{clean_topic}» (предмет: {subject}).\n"
                        "СТРОЖАЙШЕЕ ТРЕБОВАНИЕ ЯЗЫКА: 100% текста должно быть на чистом русском языке без вкрапления "
                        "казахских или английских слов (кроме трехъязычного глоссария в конце, где термины kz, ru, en).\n"
                        "Заполни все поля схемы:\n"
                        f"0. tier: «{eff_tier}»\n"
                        "1. title: точное название темы на русском языке\n"
                        "2. subject: предмет (Физика / Математика / Биология / Химия / История и т.д.)\n"
                        "3. theory_summary: глубокая академическая теория простыми словами без воды\n"
                        "4. definitions: 2-3 ключевых термина с точными определениями на русском\n"
                        "5. formulas: ключевые формулы в LaTeX с подробным пояснением величин\n"
                        "6. key_laws_and_rules: 2-3 фундаментальных правила (Важное правило)\n"
                        "7. pitfalls_and_traps: 2 частые ошибки на экзамене (Типичная ловушка)\n"
                        "8. worked_problem_statement: типовая экзаменационная задача с условием\n"
                        "9. worked_steps: 2-3 шага решения с разбалловкой [1 балл]\n"
                        "10. worked_answer: точный численный или смысловой ответ\n"
                        "11. mcq_test: 2-3 тестовых вопроса с вариантами A, B, C, D и объяснением\n"
                        "12. quiz_questions: 2 вопроса для экспресс-самопроверки (вопрос, ответ, подсказка)\n"
                        "13. glossary_terms: 3 термина на трех языках: kz, ru, en"
                    )
                    sys_prompt = (
                        "Ты ведущий методист НИШ, БИЛ и автор экзаменационных пособий. "
                        "Твой текст глубок, точен, структурирован и СТРОГО на русском языке."
                    )
                else:
                    prompt = (
                        f"«{clean_topic}» тақырыбы бойынша «{eff_tier}» деңгейіндегі оқулық / ТЖБ конспектісін құрастыр "
                        f"(пән: {subject}).\n"
                        "МАҢЫЗДЫ ТАЛАП: Барлық мазмұн 100% ТАЗА ҚАЗАҚ ТІЛІНДЕ болуы тиіс "
                        "(тек соңындағы үштілді сөздікте kz, ru, en беріледі).\n"
                        "Схеманың барлық өрістерін қазақша толтыр:\n"
                        f"0. tier: «{eff_tier}»\n"
                        "1. title: тақырыптың қазақша нақты атауы\n"
                        "2. subject: пән (Физика / Математика / Биология / Химия / Қазақстан тарихы)\n"
                        "3. theory_summary: терең академиялық теория, қарапайым тілмен\n"
                        "4. definitions: 2-3 негізгі термин мен анықтамалары\n"
                        "5. formulas: LaTeX форматындағы негізгі формулалар мен шамалар түсіндірмесі\n"
                        "6. key_laws_and_rules: 2-3 басты заңдылық (Есте сақта!)\n"
                        "7. pitfalls_and_traps: емтихандағы 2 жиі қателік (Жиі қате)\n"
                        "8. worked_problem_statement: ТЖБ форматындағы типтік есеп берілгені\n"
                        "9. worked_steps: [1 балл] дескрипторларымен шешу қадамдары\n"
                        "10. worked_answer: нақты соңғы жауап\n"
                        "11. mcq_test: A, B, C, D нұсқалары мен түсіндірмесі бар 2-3 тест сұрағы\n"
                        "12. quiz_questions: өзіңді тексеруге арналған 2 экспресс сұрақ\n"
                        "13. glossary_terms: 3 терминнің үш тілдегі аудармасы: kz, ru, en"
                    )
                    sys_prompt = (
                        "Сен НЗМ, БИЛ жетекші әдіскері және оқулық / ТЖБ құрастырушысысың. "
                        "Мазмұның терең, ғылыми және тек қазақ тілінде сапалы жасалған."
                    )

                res = await asyncio.wait_for(
                    router.chat_structured(
                        schema=CompactHandbookSchema,
                        prompt=prompt,
                        system_prompt=sys_prompt,
                    ),
                    timeout=timeout,
                )
                if res and res.title and (res.theory_summary or res.definitions):
                    if not getattr(res, "tier", None):
                        res.tier = eff_tier
                    return expand_compact_to_super_handbook(res, lang=clean_lang)
        except Exception:
            pass

    return generate_fallback_super_handbook(clean_topic, subject, tier=eff_tier, lang=clean_lang)


def generate_study_notes(
    c, user, topic, subject="Общее", task_id=None, structured_data: dict | None = None
):
    clean_topic = (topic or "Учебный материал").strip() or "Учебный материал"
    low = clean_topic.lower()
    if subject in ("Общее", "", None):
        subject = detect_subject_from_topic(clean_topic)

    # 1. Use structured data from deep LLM if provided
    matched = None
    if structured_data:
        title = structured_data["title"]
        subj = structured_data.get("subject") or subject
        summary_text = structured_data["summary"]
        cards = structured_data["cards"]
        formulas = structured_data.get("formulas", [])
    else:
        # 2. Find curated match or build default structured summary
        for kw, item in CURATED_NOTES.items():
            if kw in low:
                matched = item
                break

        if matched:
            title = matched["title"]
            subj = matched["subject"]
            summary_text = matched["summary"]
            cards = matched["cards"]
            formulas = matched.get("formulas", [])
        elif subject == "Биология":
            title = f"Биология: {clean_topic[0].upper() + clean_topic[1:]}"
            subj = "Биология"
            summary_text = (
                f"🌿 **{title}**\n\n"
                f"💡 **Биологическая сущность и ключевые закономерности:**\n"
                f"• Изучение фундаментального процесса «{clean_topic}», его клеточной локализации и биосферного значения.\n"
                f"• Клеточные органеллы и структуры (хлоропласты, мембраны тилакоидов, строма, пигменты хлорофилла).\n"
                f"• Преобразование солнечной энергии в энергию химических связей (синтез глюкозы, выход АТФ и НАДФ·Н).\n\n"
                f"🧬 **Ключевые этапы и фазы процесса:**\n"
                f"1. Световая фаза: поглощение фотонов хлорофиллом, фотолиз воды с выделением свободного кислорода O₂, синтез АТФ.\n"
                f"2. Темновая фаза (Цикл Кальвина): фиксация углекислого газа CO₂ ферментом Рубиско и синтез углеводов (глюкозы C₆H₁₂O₆).\n"
                f"3. Экологическое значение: обогащение атмосферы кислородом, создание первичного органического вещества для всех трофических цепей.\n\n"
                f"🎯 **Чек-лист для самопроверки:**\n"
                f"✓ В каких структурах растительной клетки протекают световая и темновая фазы?\n"
                f"✓ Каково итоговое химическое уравнение процесса?\n"
                f"✓ Какие факторы влияют на интенсивность процесса (освещенность, концентрация CO₂, температура)?"
            )
            cards = [
                {
                    "q": f"В каких органеллах и структурах клетки протекает {clean_topic}?",
                    "a": "В хлоропластах: световая фаза протекает на мембранах тилакоидов, темновая фаза — в строме хлоропласта.",
                },
                {
                    "q": f"Каково главное биохимическое уравнение темы «{clean_topic}»?",
                    "a": "6 CO₂ + 6 H₂O + энергия света (hν) → C₆H₁₂O₆ (глюкоза) + 6 O₂ (кислород).",
                },
                {
                    "q": "В чем заключается космическая роль зеленых растений по В.И. Вернадскому?",
                    "a": "В аккумуляции солнечной энергии и поддержании биосферного баланса углекислого газа и кислорода.",
                },
            ]
            formulas = ["6 CO₂ + 6 H₂O + hν → C₆H₁₂O₆ + 6 O₂", "АТФ + H₂O ⇄ АДФ + Ф + 40 кДж/моль"]
        elif subject == "Химия":
            title = f"Химия: {clean_topic[0].upper() + clean_topic[1:]}"
            subj = "Химия"
            summary_text = (
                f"⚗️ **{title}**\n\n"
                f"💡 **Химическая сущность и основы темы:**\n"
                f"• Классификация реагентов, механизмы химического взаимодействия и условия протекания реакций по теме «{clean_topic}».\n"
                f"• Электронное строение атомов, степени окисления и химические связи.\n"
                f"• Термодинамические факторы: экзотермический/эндотермический характер, влияние катализаторов и температуры.\n\n"
                f"🎯 **Чек-лист для самопроверки:**\n"
                f"✓ Умеете ли вы составлять уравнения реакций и уравнивать коэффициенты методом электронного баланса?\n"
                f"✓ Знаете ли качественные признаки протекания реакций (выпадение осадка, выделение газа, изменение окраски)?"
            )
            cards = [
                {
                    "q": f"Каковы главные закономерности в теме «{clean_topic}»?",
                    "a": "Закон сохранения массы веществ и закон постоянства состава в химических превращениях.",
                },
            ]
            formulas = ["n = m / M = V / V_m", "c = n / V"]
        else:
            title = f"Конспект: {clean_topic[0].upper() + clean_topic[1:]}"
            subj = subject or "Общее"
            summary_text = (
                f"📌 **{title}**\n"
                f"Предмет: {subj}\n\n"
                f"💡 **Основные понятия темы:**\n"
                f"• Систематизация ключевых определений и законов по теме «{clean_topic}».\n"
                f"• Взаимосвязь величин, сущность явлений и практическое применение.\n\n"
                f"🎯 **Чек-лист для самопроверки:**\n"
                f"1. Можете ли вы сформулировать главное определение темы своими словами?\n"
                f"2. Знаете ли вы базовые закономерности и ключевые характеристики темы?\n"
                f"3. Умеете ли решать типовые практические задания по теме?"
            )
            cards = [
                {
                    "q": f"В чем основная суть темы «{clean_topic}»?",
                    "a": f"Изучение фундаментальных законов и практического применения в рамках дисциплины {subj}.",
                },
                {
                    "q": f"Какой первый шаг при освоении темы «{clean_topic}»?",
                    "a": "Выделить ключевые определения, понять взаимосвязь параметров и разобрать типовой пример.",
                },
            ]
            formulas = []

    # Build markdown document file
    md_content = (
        f"# {title}\n**Предмет:** {subj}\n\n"
        + summary_text
        + "\n\n## Карточки для самопроверки\n\n"
    )
    for i, card in enumerate(cards, 1):
        md_content += f"**Вопрос {i}:** {card['q']}\n*Ответ:* {card['a']}\n\n"

    file_bytes = md_content.encode("utf-8")
    filename = f"Konspekt_{translit(clean_topic)}.md"

    # Save to documents table
    doc_id = str(uuid4())
    preview_data = {
        "type": "study_note",
        "title": title,
        "topic": clean_topic,
        "subject": subj,
        "task_id": task_id,
        "formulas": formulas,
        "summary": summary_text,
        "cards": cards,
    }

    c.execute(
        "INSERT INTO documents VALUES(?,?,?,?,?,?)",
        (doc_id, user, title, "txt", json.dumps(preview_data, ensure_ascii=False), md_content),
    )
    if task_id:
        from app.provenance import add_origins, origins_for

        inherited = origins_for(c, user, "task", task_id)
        if inherited:
            add_origins(c, user, "document", doc_id, inherited)
    revision(c, user)
    changed(c, user, "document.created", doc_id)

    return {
        "document_id": doc_id,
        "title": title,
        "subject": subj,
        "summary_text": summary_text,
        "filename": filename,
        "file_bytes": file_bytes,
        "flashcards": cards,
    }
