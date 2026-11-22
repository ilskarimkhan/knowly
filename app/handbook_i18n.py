"""app/handbook_i18n.py - Internationalization & Monolingual Consistency Engine.

Enforces 100% strict monolingual output (Kazakh or Russian) for publishing-grade
educational handbooks (Оқулық / ТЖБ / СОЧ), eliminating language cocktails.
Trilingual text (KZ / RU / EN) is permitted strictly and exclusively in the final glossary.
"""

from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# Language Detection
# ---------------------------------------------------------------------------

# Distinct Kazakh Cyrillic glyphs that do not exist in Russian alphabet
_KZ_SPECIFIC_CHARS_RE = re.compile(r"[әіңғүұқөһӘІҢҒҮҰҚӨҺ]")

# Frequent Kazakh grammatical markers, keywords, and postpositions
_KZ_STEMS_RE = re.compile(
    r"\b(?:"
    r"тжб|бжб|тоқсан|сынып|оқулық|сабақ|есеп|есептер|дайындық|пәні|"
    r"бойынша|туралы|үшін|және|негіздері|ережесі|анықтамасы|"
    r"шешуі|бағалау|дескриптор|жауабы|бөлімі|сұрақ|нұсқа|дәлелдеу|"
    r"қозғалыс|дене|күш|жылдамдық|үдеу|энергия|нәруыз|фермент|жасуша|"
    r"теңдеу|бұрыш|шеңбер|жазықтық|қима|тригонометриялық"
    r")\b",
    re.IGNORECASE,
)


def detect_document_language(text: str, default: str = "kz") -> str:
    """Detects whether user prompt/topic demands a Kazakh ('kz') or Russian ('ru') handbook.

    Rules:
    1. If specific Kazakh characters (ә, і, ң, ғ, ү, ұ, қ, ө, һ) exist -> 'kz'.
    2. If common Kazakh academic stems (тжб, сынып, оқулық, бойынша, т.б.) exist -> 'kz'.
    3. If prompt is primarily Russian Cyrillic -> 'ru'.
    4. Otherwise fallback to default.
    """
    if not text:
        return default

    clean = text.strip()

    # Rule 1: Specific Kazakh letters
    if _KZ_SPECIFIC_CHARS_RE.search(clean):
        return "kz"

    # Rule 2: Kazakh morphological keywords
    if _KZ_STEMS_RE.search(clean):
        return "kz"

    # Rule 3: Russian keywords or Cyrillic dominance without Kazakh signals
    cyrillic_chars = len(re.findall(r"[а-яёА-ЯЁ]", clean))
    if cyrillic_chars >= 3:
        # User explicitly asked in Russian
        return "ru"

    return default


# ---------------------------------------------------------------------------
# Centralized I18N String Catalog
# ---------------------------------------------------------------------------

I18N_HANDBOOK_STRINGS: dict[str, dict[str, str]] = {
    "kz": {
        # Cover page
        "cover_badge_label": "ДАЙЫНДЫҚ ОҚУЛЫҒЫ",
        "cover_author_label": "Құрастырушы:",
        "cover_author_val": "Knowly AI Education Council",
        "cover_standard_label": "Оқу стандарты:",
        "cover_standard_val": "ҚР Оқу-ағарту министрлігінің мемлекеттік стандарты (НЗМ / БИЛ бейіні)",
        "cover_level_label": "Академиялық деңгей:",
        "cover_level_val": "А-деңгей (Тереңдетілген бағдарлама)",
        "cover_doc_type_label": "Құжат түрі:",
        "cover_doc_type_val": "Ресми оқу-әдістемелік суперконспект",
        "grade_suffix": "-СЫНЫП",
        "term_label": "1-тоқсан",
        "subtitle_template": "1-тоқсан: оқулық және ТЖБ-ға (СОЧ) дайындық кешені",
        # Running headers & Footers
        "running_prep_standard": "МЭСК / НЗМ / БИЛ СТАНДАРТЫ",
        "page_x_of_y": "бет",
        # Navigation / TOC & Tips
        "toc_title": "МАЗМҰНЫ ЖӘНЕ ОҚУ ӘДІСТЕМЕСІ",
        "how_to_study_title": "ӘДІСТЕМЕЛІК НҰСҚАУЛЫҚ (HOW TO STUDY)",
        "how_to_study_default": (
            "<b>ҚАЛАЙ ОҚУ КЕРЕК:</b> Әр бөлім: оқу мақсаты → анықтама мен мағынасы → "
            "формула (қорытылуымен) → шешілген мысалдар (ТЖБ форматында, балл қою критерийлерімен) → "
            "есте сақта / жиі қате → өзіңді тексер.<br/>"
            "Соңында — спецификация бойынша толық ТЖБ сынақ нұсқасы, формулалар шпаргалкасы және үштілді сөздік."
        ),
        "guidelines_label": "Нақты нұсқаулықтар:",
        # Exam Specification Table
        "spec_title": "ТЖБ / СОЧ СПЕЦИФИКАЦИЯ КАРТАСЫ",
        "spec_col_code": "Мақсат коды",
        "spec_col_skill": "Тексерілетін білім мен дағды",
        "spec_col_level": "Ойлау деңгейі",
        "spec_col_task": "Тапсырма",
        "spec_col_mark": "Балл",
        "cognitive_know_understand": "Білу және түсіну",
        "cognitive_apply": "Қолдану",
        "cognitive_higher": "Жоғары деңгей дағдылары",
        # Section Headings & Callouts
        "sec_label": "Бөлім",
        "def_title": "Анықтама.",
        "rule_title": "Есте сақта!",
        "trap_title": "Жиі қате.",
        "variables_label": "Шамалар мен өлшем бірліктер:",
        # Worked Examples
        "worked_example_label": "Мысал",
        "task_statement_label": "Тапсырма:",
        "solution_label": "Шешуі.",
        "step_prefix": "Қадам",
        "final_answer_label": "Жауабы:",
        "pitfall_warning_label": "Ескерту (жиі қате):",
        # Self Check
        "quiz_title": "Өзіңді тексер",
        "quiz_answer_label": "Жауабы:",
        "quiz_hint_label": "Нұсқау:",
        # Simulator
        "sim_title_suffix": "бойынша 1-тоқсандық ТЖБ сынақ нұсқасы",
        "sim_time_label": "Уақыты:",
        "sim_min": "минут",
        "sim_max_marks_label": "Максималды балл:",
        "sim_pass_score_label": "Өту балы:",
        "sec_a_title": "СЕКЦИЯ А: Тест тапсырмалары (бір дұрыс жауапты таңдаңыз)",
        "sec_b_title": "СЕКЦИЯ В: Құрылымдалған контекстік есептер",
        # Cheat Sheet & Glossary
        "formula_cheatsheet_title": "ФОРМУЛАЛАР ЖИНАҒЫ (ШПАРГАЛКА)",
        "glossary_title": "ҮШТІЛДІ АКАДЕМИЯЛЫҚ ГЛОССАРИЙ",
        "glossary_col_kz": "Қазақша (KZ)",
        "glossary_col_ru": "Русский (RU)",
        "glossary_col_en": "English (EN)",
        "glossary_col_def": "Анықтамасы",
        "default_figure_caption": "ғылыми сұлбасы мен құбылыс моделі",
        "file_prefix": "Oqulyq",
    },
    "ru": {
        # Cover page
        "cover_badge_label": "ПОДГОТОВИТЕЛЬНОЕ ПОСОБИЕ К СОЧ",
        "cover_author_label": "Составитель:",
        "cover_author_val": "Knowly AI Education Council",
        "cover_standard_label": "Образовательный стандарт:",
        "cover_standard_val": "Государственный стандарт Минпросвещения РК (профиль НИШ / БИЛ)",
        "cover_level_label": "Академический уровень:",
        "cover_level_val": "Продвинутый уровень (Профильная программа)",
        "cover_doc_type_label": "Тип документа:",
        "cover_doc_type_val": "Официальное учебно-методическое пособие",
        "grade_suffix": " КЛАСС",
        "term_label": "1 четверть",
        "subtitle_template": "1 четверть: учебное пособие и комплекс подготовки к СОЧ / ТЖБ",
        # Running headers & Footers
        "running_prep_standard": "СТАНДАРТ МЭСК / НИШ / БИЛ",
        "page_x_of_y": "стр.",
        # Navigation / TOC & Tips
        "toc_title": "СОДЕРЖАНИЕ И МЕТОДИКА ОБУЧЕНИЯ",
        "how_to_study_title": "МЕТОДИЧЕСКИЕ РЕКОМЕНДАЦИИ (HOW TO STUDY)",
        "how_to_study_default": (
            "<b>КАК ИЗУЧАТЬ МАТЕРИАЛ:</b> Каждый раздел: цель обучения → научное определение и суть понятия → "
            "формула (с выводом) → разобранные примеры (в формате СОЧ с критериями оценивания) → "
            "важное правило / частые ошибки → самопроверка.<br/>"
            "В конце пособия — тренировочный вариант СОЧ по спецификации, шпаргалка формул и трехъязычный глоссарий."
        ),
        "guidelines_label": "Четкие рекомендации:",
        # Exam Specification Table
        "spec_title": "КАРТА СПЕЦИФИКАЦИИ СОЧ / ТЖБ",
        "spec_col_code": "Код цели",
        "spec_col_skill": "Проверяемые знания и навыки",
        "spec_col_level": "Уровень мышления",
        "spec_col_task": "Задание",
        "spec_col_mark": "Балл",
        "cognitive_know_understand": "Знание и понимание",
        "cognitive_apply": "Применение",
        "cognitive_higher": "Навыки высокого порядка",
        # Section Headings & Callouts
        "sec_label": "Раздел",
        "def_title": "Определение.",
        "rule_title": "Важное правило!",
        "trap_title": "Типичная ошибка.",
        "variables_label": "Величины и единицы измерения:",
        # Worked Examples
        "worked_example_label": "Пример",
        "task_statement_label": "Условие задачи:",
        "solution_label": "Решение.",
        "step_prefix": "Шаг",
        "final_answer_label": "Ответ:",
        "pitfall_warning_label": "Предупреждение (ловушка):",
        # Self Check
        "quiz_title": "Проверь себя",
        "quiz_answer_label": "Ответ:",
        "quiz_hint_label": "Подсказка:",
        # Simulator
        "sim_title_suffix": "тренировочный вариант СОЧ за 1-четверть",
        "sim_time_label": "Время:",
        "sim_min": "минут",
        "sim_max_marks_label": "Максимальный балл:",
        "sim_pass_score_label": "Проходной балл:",
        "sec_a_title": "СЕКЦИЯ А: Тестовые задания (выберите один правильный ответ)",
        "sec_b_title": "СЕКЦИЯ В: Структурированные контекстные задачи",
        # Cheat Sheet & Glossary
        "formula_cheatsheet_title": "СБОРНИК ФОРМУЛ (ЭКЗАМЕНАЦИОННАЯ ШПАРГАЛКА)",
        "glossary_title": "ТРЕХЪЯЗЫЧНЫЙ АКАДЕМИЧЕСКИЙ ГЛОССАРИЙ",
        "glossary_col_kz": "Қазақша (KZ)",
        "glossary_col_ru": "Русский (RU)",
        "glossary_col_en": "English (EN)",
        "glossary_col_def": "Определение",
        "default_figure_caption": "научная схема и модель явления",
        "file_prefix": "Uchebnik",
    },
}


def get_i18n_strings(lang: str = "kz") -> dict[str, str]:
    """Returns the localized string catalog for the given language."""
    clean_lang = "ru" if str(lang).lower().startswith("ru") else "kz"
    return I18N_HANDBOOK_STRINGS[clean_lang]


# ---------------------------------------------------------------------------
# Topic Title Normalization (Nominative Case Engine)
# ---------------------------------------------------------------------------

_TOPIC_NOMINATIVE_MAP: dict[str, str] = {
    "тригонометрии": "Тригонометрия",
    "тригонометрия": "Тригонометрия",
    "разделу тригонометрии": "Тригонометрия",
    "кинематике": "Кинематика",
    "кинематика": "Кинематика",
    "кинематике и динамике": "Кинематика и динамика",
    "динамике": "Динамика",
    "динамика": "Динамика",
    "статике": "Статика",
    "статика": "Статика",
    "оптике": "Оптика",
    "оптика": "Оптика",
    "стереометрии": "Стереометрия",
    "стереометрия": "Стереометрия",
    "планиметрии": "Планиметрия",
    "планиметрия": "Планиметрия",
    "электродинамике": "Электродинамика",
    "электродинамика": "Электродинамика",
    "термодинамике": "Термодинамика",
    "термодинамика": "Термодинамика",
    "молекулярной физике": "Молекулярная физика",
    "молекулярная физика": "Молекулярная физика",
    "квантовой физике": "Квантовая физика",
    "квантовая физика": "Квантовая физика",
    "ядерной физике": "Ядерная физика",
    "ядерная физика": "Ядерная физика",
    "производной": "Производная",
    "производная": "Производная",
    "первообразной": "Первообразная",
    "первообразная": "Первообразная",
    "интегралам": "Интегралы",
    "интегралы": "Интегралы",
    "векторам": "Векторы",
    "векторы": "Векторы",
    "фотосинтезу": "Фотосинтез",
    "фотосинтез": "Фотосинтез",
    "фотосинтезге": "Фотосинтез",
    "жасушалық тынысалуға": "Жасушалық тынысалу",
    "жасушалық тынысалу": "Жасушалық тынысалу",
    "тынысалу": "Тынысалу",
    "монотондылыққа": "Функцияның монотондылығы",
    "монотондылығы": "Функцияның монотондылығы",
    "тригонометриялық функцияларға": "Тригонометриялық функциялар",
    "тригонометриялық функциялар": "Тригонометриялық функциялар",
}


def normalize_topic_title(raw_topic: str, language: str = "ru") -> str:
    """Normalizes raw user prompt or topic phrase into a clean Nominative Case title.

    Examples:
        'сделай суперконспект по разделу тригонометрии' -> 'Тригонометрия'
        'по разделу тригонометрии' -> 'Тригонометрия'
        'разделу тригонометрии' -> 'Тригонометрия'
        'кинематике' -> 'Кинематика'
    """
    if not raw_topic:
        return "Оқулық" if language == "kz" else "Учебник"

    t = raw_topic.strip()

    # 1. Strip common chat wrappers & command prefixes
    t = re.sub(
        r"^(?:сделай|создай|сгенерируй|напиши|подготовь|құрастыр|жаса|дайында)\s+(?:мне\s+)?",
        "",
        t,
        flags=re.IGNORECASE,
    )
    t = re.sub(
        r"^(?:суперконспект|конспект|оқулық|пособие|учебник|материал|шпаргалка(?:у)?)\s+(?:по\s+)?(?:теме|разделу|пәнінен)?\s*",
        "",
        t,
        flags=re.IGNORECASE,
    )
    t = re.sub(
        r"^(?:по\s+(?:теме|разделу|курсу)?\s*|тақырыбы\s+бойынша\s*|тарауы\s+бойынша\s*|бойынша\s*)",
        "",
        t,
        flags=re.IGNORECASE,
    )
    t = re.sub(
        r"^(?:разделу|теме|курсу)\s+",
        "",
        t,
        flags=re.IGNORECASE,
    )

    # 2. Strip trailing grade/language/format markers
    t = re.sub(
        r"[,;]?\s*(?:(?:за\s+)?10\s*(?:сынып|класс|кл)|1-?тоқсан|1-?четверть|тжб|соч|русский\s+язык|орыс\s+тілінде|қазақша|pdf|пдф).*$",
        "",
        t,
        flags=re.IGNORECASE,
    )
    t = t.strip(" :.-,«»\"'")

    # 3. Check direct dictionary map
    lower_t = t.lower()
    if lower_t in _TOPIC_NOMINATIVE_MAP:
        return _TOPIC_NOMINATIVE_MAP[lower_t]

    for k, v in _TOPIC_NOMINATIVE_MAP.items():
        if lower_t == f"разделу {k}" or lower_t == f"теме {k}" or lower_t == f"по {k}":
            return v

    # 4. Russian grammatical declension heuristics for academic nouns
    if lower_t.endswith("ии") and len(lower_t) > 4:
        cand = t[:-2] + "ия"
        return cand.capitalize()
    if lower_t.endswith("ой физике"):
        return (t[:-9] + "ая физика").capitalize()
    if lower_t.endswith("ике") and len(lower_t) > 4:
        cand = t[:-3] + "ика"
        return cand.capitalize()

    # 5. Fallback: Capitalize first letter
    return t[0].upper() + t[1:] if t else ("Тригонометрия" if language == "ru" else "Тригонометрия")
