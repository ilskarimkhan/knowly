"""app/latex_sanitizer.py - Unified LaTeX, Math, Prose, and Monolingual Sanitization Engine.

Eliminates all raw LaTeX leaks, heals JSON control-character collisions (\\neq, \\frac, \\times, \\beta),
unifies decimal commas, wraps Cyrillic subscripts/text inside math mode, cleans tautological labels,
and converts inline/multiline Markdown lists into clean editorial HTML.
"""

from __future__ import annotations

import re

# LaTeX command names that should be escaped in JSON pre-parsing
_LATEX_COMMANDS = (
    r"frac|forall|text|tg|ctg|tan|theta|times|to|tau|tfrac|triangle|tilde|"
    r"beta|binom|bar|begin|mathbf|mathbb|boldsymbol|bullet|"
    r"neq|nu|nabla|notin|not|natural|"
    r"right|rightarrow|Rightarrow|rho|ref|"
    r"alpha|sin|cos|left|pm|mp|pi|sqrt|operatorname|sum|Delta|mu|approx|cdot|in|le|ge|"
    r"log|ln|lim|infty|int|partial|vec|hat|cot|sec|csc|arcsin|arccos|arctg|arcctg|setminus"
)

_JSON_UNESCAPED_SLASH_RE = re.compile(rf"(?<!\\)\\(?=(?:{_LATEX_COMMANDS})\b)")

_CYRILLIC_RE = re.compile(r"[а-яА-ЯёЁәіңғүұқөһӘІҢҒҮҰҚӨҺ]")

# Decorative LLM emojis to strip from academic prose
_EMOJI_NUM_MAP = {
    "1️⃣": "1.",
    "2️⃣": "2.",
    "3️⃣": "3.",
    "4️⃣": "4.",
    "5️⃣": "5.",
    "6️⃣": "6.",
    "7️⃣": "7.",
    "8️⃣": "8.",
    "9️⃣": "9.",
}
_DECORATIVE_EMOJI_RE = re.compile(r"[📊🔄⚖️⏱️🏛️⏳🎯💡✅⚠️📌🔥🚀✨📘📗📙📕🧠📐✍️🖨️🔎]")

# Banned calques and direct transliterations in Sciences & Geography
_TERMINOLOGY_REPLACEMENTS_RU = [
    (r"\bгаппон(?:ы|ов|ам|ами|ах)?\b", "щелевые контакты"),
    (r"\bнодс(?:ы|ов|ам|ами|ах)?\s+Ранвье\b", "перехваты Ранвье"),
    (r"\bрелаксационн(?:ый|ого|ому|ым|ом)\s+потенциал(?:а|у|ом|е)?\b", "потенциал покоя"),
    (r"\bмембранный\s+потенциал\s+покоя\b", "потенциал покоя"),
    (r"\bдеполяризационн(?:ый|ого|ому|ым|ом)\b", "деполяризующий"),
    (r"\bгиперполяризационн(?:ый|ого|ому|ым|ом)\b", "гиперполяризующий"),
    (
        r"\bМеланхолическ(?:ое|ого|им)\s+и\s+Лигурийск(?:ое|ого|им)\b",
        "Канарское (Атлантическое) и Лигурийское",
    ),
    (r"\bМеланхолическ(?:ое|ого|ому|им)\b", "Средиземноморское"),
    (r"полупр差ом", "полуразностью"),
]

_TERMINOLOGY_REPLACEMENTS_KZ = [
    (r"\bтұздық\s+(?:өткізгіштік|өткізу)\b", "секірмелі өткізгіштік"),
    (r"\bсольтаторлық\s+(?:өткізгіштік|өткізу)\b", "секірмелі өткізгіштік"),
    (r"\bнодс(?:тар)?\b", "Ранвье үзілістері"),
    (r"\bрелаксациялық\s+потенциал\b", "тыныштық потенциалы"),
    (r"\bжапырақтылық\b", "қоюлану (конденсация)"),
    (r"\bсуықтық\s+буы\b", "су буы"),
    (r"\bсуықтық\b", "аңызақ жел"),
    (r"\bтозаң\s+дауылы\b", "шаңды дауыл"),
    (r"\bрадиациялық\s+тепе-теңдік\b", "радиациялық теңгерім"),
    (r"\bжыйынтыктоо\s+формулас[ıы]\b", "қосындыны көбейтіндіге түрлендіру формуласы"),
    (r"\bөнд[іi]р[іi]с\s+формулас[ıы]\b", "көбейтіндіні қосындыға түрлендіру формуласы"),
    (r"формуласı", "формуласы"),
]


def heal_json_control_char_latex(text: str) -> str:
    """Repairs LaTeX commands corrupted into ASCII control characters by json.loads().

    Examples:
        '\\x0crac{a}{b}' -> '\\frac{a}{b}'
        '\\x09imes'      -> '\\times'
        '\\x08eta'       -> '\\beta'
        '\\x0dight'      -> '\\right'
        'x\\neq0' (where \\n became LF + 'eq0') -> 'x \\neq 0'
    """
    if not text:
        return text

    # \f (0x0c) collisions
    text = re.sub(r"\x0c(?=(?:rac|orall|lat)\b)", r"\\f", text)
    text = text.replace("\x0crac", r"\frac")

    # \t (0x09) collisions
    text = re.sub(
        r"\x09(?=(?:imes|ext|heta|an|g|o|au|frac|riangle|ilde)\b)",
        r"\\t",
        text,
    )
    text = text.replace("\x09imes", r"\times").replace("\x09ext", r"\text")

    # \b (0x08) collisions
    text = re.sub(
        r"\x08(?=(?:eta|inom|ar|egin|ig|ullet|mod)\b)",
        r"\\b",
        text,
    )
    text = text.replace("\x08eta", r"\beta")

    # \r (0x0d) collisions (only when not \r\n)
    text = re.sub(
        r"\x0d(?=(?:ight|ightarrow|ho|ef|angle|ad)\b)",
        r"\\r",
        text,
    )

    # \n (0x0a) collisions: e.g. "x\neq0" parsed as "x" + LF + "eq0"
    text = re.sub(
        r"(?<=[a-zA-Z0-9\}\)\s])\n(?=eq\s*[0-9a-zA-Z\\\{\-\+])",
        r" \\neq ",
        text,
    )
    text = re.sub(
        r"(?<=[a-zA-Z0-9\}\)\s])\n(?=(?:abla|otin)\b)",
        r" \\n",
        text,
    )
    return text


def strip_decorative_emojis(text: str) -> str:
    """Replaces emoji numerals with clean numbers and strips decorative icons."""
    if not text:
        return text
    for k, v in _EMOJI_NUM_MAP.items():
        text = text.replace(k, v)
    text = _DECORATIVE_EMOJI_RE.sub("", text)
    return text


def normalize_physical_units(text: str) -> str:
    """Normalizes unit abbreviations and missing spaces outside math mode ($ ... $)."""
    if not text:
        return text
    parts = text.split("$")
    for i in range(0, len(parts), 2):
        s = parts[i]
        s = re.sub(r"(\d+(?:[\.,]\d+)?)\s*km\b", r"\1 км", s)
        s = re.sub(r"(\d+(?:[\.,]\d+)?)\s*mm\b", r"\1 мм", s)
        s = re.sub(r"(\d+(?:[\.,]\d+)?)\s*m/s\b", r"\1 м/с", s)
        s = re.sub(r"(\d+(?:[\.,]\d+)?)\s*(?:g/m³|g/m\^3|g/m3)\b", r"\1 г/м³", s)
        s = re.sub(r"(\d+(?:[\.,]\d+)?)\s*(?:W/m²|W/m\^2|W/m2|Вт/м2)\b", r"\1 Вт/м²", s)
        # Fix missing space before Cyrillic units & points: "1балл" -> "1 балл", "200мм" -> "200 мм"
        s = re.sub(r"(\d)(балл(?:а|ов)?)\b", r"\1 \2", s, flags=re.IGNORECASE)
        s = re.sub(r"(\d)(мм|см|км|м/с|МВт|кВт|кг|г/м³)\b", r"\1 \2", s)
        # Fix missing space after sentence-ending period before Capital Cyrillic letter: "жизни.На" -> "жизни. На"
        s = re.sub(r"([а-яёәіңғүұқөһ])\.([А-ЯЁӘІҢҒҮҰҚӨҺ])", r"\1. \2", s)
        parts[i] = s
    return "$".join(parts)


def clean_internal_ids(text: str) -> str:
    """Strips internal draft figure/table identifiers and LLM self-talk artifacts."""
    if not text:
        return text
    # (см. fig_7_1) or (см. рис. 3.1) -> ''
    text = re.sub(r"\(?(?:см\.?\s*)?fig_\d+(?:_\d+)?\)?", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\(\s*см\.?\s*рис(?:унок|\.)?\s*\d+\.\d+\s*\)", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\bfig_\d+(?:_\d+)?\b", "", text, flags=re.IGNORECASE)
    # Strip trailing orphan "Таблица 5.1: Название..." stuck at the end of a paragraph
    text = re.sub(r"\s+Таблица\s+\d+(?:\.\d+)?\s*:\s*[^\.!\?\n]{5,90}$", "", text)
    # Strip LLM self-questioning dialogue ("arccos нечётна? Нет, arccos..." or "нечётная? (см. формула)")
    text = re.sub(r"[а-яА-Яa-zA-Z\s]{1,25}\?\s*Нет,\s*", "", text)
    text = re.sub(r"\?\s*\(см\.?\s*формул[ауы]\)", "", text, flags=re.IGNORECASE)
    # Strip unmatched trailing double quote at the very end of string
    if text.endswith('"') and text.count('"') == 1:
        text = text[:-1].rstrip()
    return re.sub(r"[ \t]{2,}", " ", text).strip()


def clean_definition_text(term: str, definition: str) -> str:
    """Eliminates tautological term repetition at the start of a definition.

    Example:
        term='Место', definition='Место – конкретный географический пункт...'
        -> 'Конкретный географический пункт...'
    """
    if not definition:
        return ""
    d = definition.strip()
    t = (term or "").strip()
    if t:
        # Direct prefix match: "Место — ...", "Место - ...", "Место: ..."
        esc_t = re.escape(t)
        d = re.sub(
            rf"^(?:это\s+)?{esc_t}\s*(?:—|–|-|:|\s+это\b)\s*(?:это\s+)?",
            "",
            d,
            flags=re.IGNORECASE,
        )
        # Adjective + term prefix match: "Географическое пространство – совокупность..." for term "Пространство"
        m = re.match(r"^([^—–\-:]{2,45}?)\s*(?:—|–|-)\s*(.+)$", d, flags=re.DOTALL)
        if m:
            lhs, rhs = m.group(1).strip(), m.group(2).strip()
            if len(lhs.split()) <= 3 and lhs.lower().endswith(t.lower()):
                rhs = re.sub(r"^это\s+", "", rhs, flags=re.IGNORECASE)
                d = rhs
    if d and d[0].islower() and _CYRILLIC_RE.match(d[0]):
        d = d[0].upper() + d[1:]
    return d


def clean_example_title(title: str) -> str:
    """Strips redundant 'Пример 1.1:' / 'Мысал 1:' prefixes from worked example titles."""
    if not title:
        return ""
    s = str(title).strip()
    # Repeatedly strip leading "Пример 1.1:", "Пример 1 (базовый):", "Мысал 2.1 -"
    for _ in range(2):
        s = re.sub(
            r"^(?:Пример|Мысал|Задача|Кейс|Тапсырма)\s*\d*(?:\.\d+)?\s*[:.\-–]?\s*",
            "",
            s,
            flags=re.IGNORECASE,
        ).strip()
    # Clean outer parentheses if the entire remaining title is just "(Кейс-анализ)"
    m_paren = re.match(r"^\(([^()]+)\)\s*[:.\-–]?\s*(.*)$", s)
    if m_paren:
        badge_part = m_paren.group(1).strip()
        rest_part = m_paren.group(2).strip()
        s = f"{badge_part}: {rest_part}" if rest_part else badge_part
    if s and s[0].islower():
        s = s[0].upper() + s[1:]
    return s


def clean_step_action(action: str) -> str:
    """Strips redundant 'Шаг 1:' / '1.' prefixes from solution step descriptions."""
    if not action:
        return ""
    s = str(action).strip()
    for _ in range(2):
        s = re.sub(
            r"^(?:(?:\d+[\.\)])\s*)?(?:Шаг|Қадам|Этап|Step)\s*\d*\s*[:.\-–]?\s*",
            "",
            s,
            flags=re.IGNORECASE,
        ).strip()
        s = re.sub(r"^\d+[\.\)]\s+", "", s).strip()
    if s and s[0].islower() and _CYRILLIC_RE.match(s[0]):
        s = s[0].upper() + s[1:]
    return s


def sanitize_json_latex_preparse(raw_text: str) -> str:
    """Safely escapes single unescaped backslashes before LaTeX commands in JSON."""
    if not raw_text:
        return raw_text
    return _JSON_UNESCAPED_SLASH_RE.sub(r"\\\\", raw_text)


def collapse_double_backslashes(text: str) -> str:
    """Collapses accidental double backslashes before LaTeX commands in plain text."""
    if not text:
        return text
    return re.sub(r"\\\\(?=[a-zA-Z])", r"\\", text)


def normalize_decimal_commas(text: str) -> str:
    """Normalizes Russian-style decimal numbers with comma outside math mode (0{,}5 -> 0,5)."""
    if not text:
        return text
    return re.sub(r"(\d+)\{,\}(\d+)", r"\1,\2", text)


def repair_truncated_fractions(math_expr: str) -> str:
    """Repairs truncated \\frac{num} missing its denominator {den} so KaTeX never renders an error."""
    if not math_expr or r"\frac" not in math_expr:
        return math_expr
    # Known half-angle tangent truncation: \frac{1 - \cos\alpha} -> \frac{1 - \cos\alpha}{1 + \cos\alpha}
    math_expr = re.sub(
        r"\\d?frac\{\s*1\s*-\s*\\cos\s*(\\?[a-zA-Z0-9]+)\s*\}(?!\s*\{)",
        r"\\frac{1 - \\cos \1}{1 + \\cos \1}",
        math_expr,
    )
    # Generic dangling \frac{A} without following {B}
    math_expr = re.sub(
        r"\\d?frac\{([^{}]*)\}(?!\s*\{)",
        r"(\1)",
        math_expr,
    )
    return math_expr


def wrap_cyrillic_in_math_segment(math_expr: str) -> str:
    """Wraps Cyrillic words and subscripts inside a LaTeX math expression into \\text{...}."""
    if not math_expr:
        return math_expr

    # Replace raw asterisk multiplication in math with \cdot
    math_expr = re.sub(r"(?<=[0-9a-zA-Z\}])\s*\*\s*(?=[0-9a-zA-Z\\])", r" \\cdot ", math_expr)
    math_expr = repair_truncated_fractions(math_expr)

    if not _CYRILLIC_RE.search(math_expr):
        return math_expr

    # Fix Cyrillic subscripts without braces: P_реальная -> P_{\text{реальная}}
    math_expr = re.sub(
        r"_([а-яёА-ЯЁӘІҢҒҮҰҚӨҺәіңғүұқөһ]+)",
        r"_{\\text{\1}}",
        math_expr,
    )

    parts = re.split(r"(\\text\{[^\}]*\})", math_expr)
    new_parts = []
    for part in parts:
        if part.startswith(r"\text{"):
            new_parts.append(part)
        else:
            subbed = re.sub(
                r"([а-яёА-ЯЁӘІҢҒҮҰҚӨҺәіңғүұқөһ]+(?:\s+[а-яёА-ЯЁӘІҢҒҮҰҚӨҺәіңғүұқөһ]+)*)",
                r"\\text{\1}",
                part,
            )
            new_parts.append(subbed)
    return "".join(new_parts)


def clean_terminology_calques(text: str, language: str = "ru") -> str:
    """Replaces erroneous machine-translation calques with precise academic terms."""
    if not text:
        return text
    clean_lang = (language or "ru").lower().strip()
    replacements = (
        _TERMINOLOGY_REPLACEMENTS_RU if clean_lang == "ru" else _TERMINOLOGY_REPLACEMENTS_KZ
    )
    for pattern, repl in replacements:
        text = re.sub(pattern, repl, text, flags=re.IGNORECASE)
    return text


def repair_unbalanced_math_delimiters(text: str) -> str:
    """Repairs unbalanced single dollar signs and bare LaTeX commands outside math mode."""
    if not text:
        return text

    # Remove corrupted prefix fragments or rogue CJK before LaTeX
    text = re.sub(r"(?:\bь\s+|[\u4e00-\u9fff])(?=\\(?:alpha|beta|frac|sin|cos|tg|ctg))", "", text)

    # Fix Cyrillic subscript in plain prose: P_реальная -> $P_{\text{реальная}}$
    if "$" not in text:
        text = re.sub(
            r"\b([A-Za-z])_([а-яёА-ЯЁӘІҢҒҮҰҚӨҺәіңғүұқөһ]{2,})\b",
            r"$\1_{\\text{\2}}$",
            text,
        )

    # Pure standalone formula without Cyrillic letters
    if not _CYRILLIC_RE.search(text) and "\\" in text and "$" not in text:
        clean = repair_truncated_fractions(collapse_double_backslashes(text).strip())
        return f"${clean}$"

    # Fix broken 'operatorname{tg}' missing leading backslash
    text = re.sub(r"(?<!\\)\boperatorname\{", r"\\operatorname{", text)

    bare_latex_token = re.compile(
        r"(?<!\$)(?:[-+]?\s*\\(?:d?frac\{(?:[^{}]*|\{[^{}]*\})*\}\{(?:[^{}]*|\{[^{}]*\})*\}|"
        r"operatorname\{[^\}]*\}(?:\s*(?:\\[a-zA-Z]+|[a-zA-Z0-9_^{}]+))?|"
        r"sin\s*\\left\(|cos\s*\\left\(|tan\s*\\left\(|"
        r"times\s*10\^\{[^\}]*\}|"
        r"sqrt\{(?:[^{}]*|\{[^{}]*\})*\}|"
        r"(?:alpha|beta|pi|theta|pm|mp|Delta|mu|le|ge|neq|approx|infty|in|setminus)\b"
        r"))(?!\$)"
    )

    segments = text.split("$")
    repaired_segments = []

    for idx, seg in enumerate(segments):
        if idx % 2 == 1:
            clean_math = collapse_double_backslashes(seg)
            clean_math = wrap_cyrillic_in_math_segment(clean_math)
            repaired_segments.append(clean_math)
        else:
            clean_seg = normalize_decimal_commas(seg)
            clean_seg = collapse_double_backslashes(clean_seg)
            clean_seg = bare_latex_token.sub(r"$\g<0>$", clean_seg)
            repaired_segments.append(clean_seg)

    if len(segments) % 2 == 0:
        res = "$".join(repaired_segments) + "$"
    else:
        res = "$".join(repaired_segments)

    final_segments = res.split("$")
    for i in range(0, len(final_segments), 2):
        s = final_segments[i]
        s = re.sub(
            r"(\\(?:sin|cos|tg|ctg|tan)\s*\\left\([^\)]*\\right\)\s*(?:=\s*[a-zA-Z0-9\-\+]+)?)",
            r"$\1$",
            s,
        )
        s = re.sub(
            r"(\\operatorname\{(?:tg|ctg|tan|cot)\}\s*(?:\\[a-zA-Z]+|[a-zA-Z]))",
            r"$\1$",
            s,
        )
        s = re.sub(
            r"([A-Za-z]\s*=\s*\d+(?:[\.,]\d+)?\s*\\times\s*10\^\{[^\}]*\}(?:\\,[^\s\$]+)?)",
            r"$\1$",
            s,
        )
        final_segments[i] = s

    return "$".join(final_segments)


def sanitize_markdown_and_latex(text: str, language: str = "ru") -> str:
    """Complete sanitization pipeline for any text field in handbook data."""
    if not text:
        return text

    t = str(text)

    # 0. Heal JSON control characters (\neq, \frac, \times, \beta, \right) and strip emojis
    t = heal_json_control_char_latex(t)
    t = strip_decorative_emojis(t)

    # 1. Clean terminology & calques
    t = clean_terminology_calques(t, language=language)

    # 2. Basic text sanitizations
    t = clean_internal_ids(t)
    t = normalize_physical_units(t)
    t = re.sub(
        r"\\ref\{[^\}]*\}",
        "иллюстрации раздела" if language == "ru" else "бөлім суретінде",
        t,
    )
    t = re.sub(r"[\u4e00-\u9fff]", "", t)  # strip rogue CJK chars

    # Strip standalone stray LaTeX line-break backslashes (`\` or `\\` on own line)
    t = re.sub(r"(?:^|\n)\s*\\{1,2}\s*(?=\n|$)", "\n", t)

    # 3. Collapse double backslashes
    t = collapse_double_backslashes(t)

    # 4. Repair math delimiters and wrap bare math
    t = repair_unbalanced_math_delimiters(t)

    # 5. Convert markdown bold **text** to <strong>text</strong> outside math mode
    parts = t.split("$")
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r"\*\*([^\*]+)\*\*", r"<strong>\1</strong>", parts[i])
    t = "$".join(parts)

    return t
