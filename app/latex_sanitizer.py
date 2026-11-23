"""app/latex_sanitizer.py - Unified LaTeX, Math, and Monolingual Sanitization Engine.

Eliminates all raw LaTeX leaks, handles KaTeX escaping, unifies decimal commas,
enforces proper text blocks inside math mode, and cleans cross-lingual/calque terminology.
"""

from __future__ import annotations

import re

# LaTeX command names that should be escaped in JSON pre-parsing
_LATEX_COMMANDS = (
    r"frac|text|tg|ctg|tan|theta|times|to|beta|binom|neq|nu|nabla|right|rho|ref|"
    r"alpha|sin|cos|left|pm|mp|pi|sqrt|operatorname|sum|Delta|mu|approx|cdot|in|le|ge|"
    r"log|ln|lim|infty|int|partial|vec|hat|bar|cot|sec|csc|arcsin|arccos|arctg|arcctg"
)

_JSON_UNESCAPED_SLASH_RE = re.compile(rf"(?<!\\)\\(?=(?:{_LATEX_COMMANDS})\b)")

_CYRILLIC_RE = re.compile(r"[а-яА-ЯёЁәіңғүұқөһӘІҢҒҮҰҚӨҺ]")

# Unbalanced Cyrillic word pattern inside math mode (2 or more Cyrillic letters)
_CYRILLIC_IN_MATH_RE = re.compile(r"([а-яёА-ЯЁӘІҢҒҮҰҚӨҺәіңғүұқөһ]{2,})")

# Banned calques and direct transliterations in Biology / Sciences
_TERMINOLOGY_REPLACEMENTS_RU = [
    (r"\bгаппон(?:ы|ов|ам|ами|ах)?\b", "щелевые контакты"),
    (r"\bнодс(?:ы|ов|ам|ами|ах)?\s+Ранвье\b", "перехваты Ранвье"),
    (r"\bрелаксационн(?:ый|ого|ому|ым|ом)\s+потенциал(?:а|у|ом|е)?\b", "потенциал покоя"),
    (r"\bмембранный\s+потенциал\s+покоя\b", "потенциал покоя"),
    (r"\bдеполяризационн(?:ый|ого|ому|ым|ом)\b", "деполяризующий"),
    (r"\bгиперполяризационн(?:ый|ого|ому|ым|ом)\b", "гиперполяризующий"),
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
]


def normalize_physical_units(text: str) -> str:
    """Normalizes latin unit abbreviations to standard Cyrillic units in Russian/Kazakh prose.

    Only applies outside math mode ($ ... $).
    km -> км, mm -> мм, m/s -> м/с, g/m³ -> г/м³, W/m² -> Вт/м²
    """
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
        parts[i] = s
    return "$".join(parts)


def clean_internal_ids(text: str) -> str:
    """Strips internal draft figure identifiers like '(см. fig_7_1)' or 'fig_1_1'."""
    if not text:
        return text
    # (см. fig_7_1) -> ''
    text = re.sub(r"\(?(?:см\.?\s*)?fig_\d+(?:_\d+)?\)?", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\bfig_\d+(?:_\d+)?\b", "", text, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", text).strip()


def sanitize_json_latex_preparse(raw_text: str) -> str:
    """Safely escapes single unescaped backslashes before LaTeX commands in JSON.

    CRITICAL RULE: Does NOT double already escaped backslashes (\\\\ -> \\\\).
    Only transforms:
        \\frac -> \\\\frac
        \\text -> \\\\text
        \\sin  -> \\\\sin
    while keeping:
        \\\\frac -> \\\\frac
        \\\\text -> \\\\text
    """
    if not raw_text:
        return raw_text

    # Use negative lookbehind to ensure we only escape single backslashes
    return _JSON_UNESCAPED_SLASH_RE.sub(r"\\\\", raw_text)


def collapse_double_backslashes(text: str) -> str:
    """Collapses accidental double backslashes before LaTeX commands in plain text."""
    if not text:
        return text
    # \\text -> \text, \\frac -> \frac, \\sin -> \sin, etc.
    return re.sub(r"\\\\(?=[a-zA-Z])", r"\\", text)


def normalize_decimal_commas(text: str) -> str:
    """Normalizes Russian-style decimal numbers with comma outside math mode.

    0{,}16 or 0{,}5 -> 0,16 or 0,5
    """
    if not text:
        return text
    # Replace digits followed by {,} followed by digits
    return re.sub(r"(\d+)\{,\}(\d+)", r"\1,\2", text)


def wrap_cyrillic_in_math_segment(math_expr: str) -> str:
    """Wraps Cyrillic words inside a LaTeX math expression into \\text{...}.

    Prevents KaTeX from rendering Cyrillic words as unspaced, overlapping italics.
    Example:
        'd = длина покрытого миелином участка' -> 'd = \\text{длина покрытого миелином участка}'
    """
    if not math_expr or not re.search(r"[а-яёА-ЯЁӘІҢҒҮҰҚӨҺәіңғүұқөһ]", math_expr):
        return math_expr

    # If already enclosed in \text{...}, leave alone
    parts = re.split(r"(\\text\{[^\}]*\})", math_expr)
    new_parts = []
    for part in parts:
        if part.startswith(r"\text{"):
            new_parts.append(part)
        else:
            # Wrap standalone Cyrillic phrases (sequences of Cyrillic words and spaces)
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

    # Remove corrupted prefix fragments like 'ь \alpha' or trailing broken dollar signs
    text = re.sub(r"(?:\bь\s+|[\u4e00-\u9fff])(?=\\(?:alpha|beta|frac|sin|cos|tg|ctg))", "", text)

    # Pure standalone formula without Cyrillic letters
    if not _CYRILLIC_RE.search(text) and "\\" in text and "$" not in text:
        clean = collapse_double_backslashes(text).strip()
        return f"${clean}$"

    # Detect standalone LaTeX expressions that are missing wrapping $ ... $
    # e.g. "Выражение \operatorname{tg} \alpha и \frac{a}{b}" -> wrap in $ ... $
    bare_latex_token = re.compile(
        r"(?<!\$)(?:[-+]?\s*\\(?:d?frac\{(?:[^{}]*|\{[^{}]*\})*\}\{(?:[^{}]*|\{[^{}]*\})*\}|"
        r"operatorname\{[^\}]*\}|"
        r"sin\s*\\left\(|cos\s*\\left\(|tan\s*\\left\(|"
        r"times\s*10\^\{[^\}]*\}|"
        r"sqrt\{(?:[^{}]*|\{[^{}]*\})*\}|"
        r"(?:alpha|beta|pi|theta|pm|mp|Delta|mu|le|ge|neq)\b"
        r"))(?!\$)"
    )

    # Split by existing $ ... $ to only process text outside math mode
    segments = text.split("$")
    repaired_segments = []

    for idx, seg in enumerate(segments):
        if idx % 2 == 1:
            # Inside math mode: ensure Cyrillic is wrapped in \text{} and no double slashes
            clean_math = collapse_double_backslashes(seg)
            clean_math = wrap_cyrillic_in_math_segment(clean_math)
            repaired_segments.append(clean_math)
        else:
            # Outside math mode: normalize decimal commas and wrap bare LaTeX expressions
            clean_seg = normalize_decimal_commas(seg)
            clean_seg = collapse_double_backslashes(clean_seg)
            clean_seg = bare_latex_token.sub(r"$\g<0>$", clean_seg)
            repaired_segments.append(clean_seg)

    # If odd number of dollar signs (unbalanced), close the last segment
    if len(segments) % 2 == 0:
        # One unclosed dollar sign
        res = "$".join(repaired_segments) + "$"
    else:
        res = "$".join(repaired_segments)

    # Fix any remaining bare commands that might have slipped through outside $ ... $
    # e.g., \operatorname{tg} \alpha -> $\operatorname{tg} \alpha$
    def _wrap_bare(m: re.Match) -> str:
        matched = m.group(0)
        return f"${matched}$"

    # Replace bare \operatorname{...} or \frac{...}{...} that are definitely outside math
    # We do a safe pass only on segments outside $
    final_segments = res.split("$")
    for i in range(0, len(final_segments), 2):
        s = final_segments[i]
        # Wrap bare formulas like \sin\left(\frac{\pi}{2}\pm\alpha\right)=
        s = re.sub(
            r"(\\(?:sin|cos|tg|ctg|tan)\s*\\left\([^\)]*\\right\)\s*(?:=\s*[a-zA-Z0-9\-\+]+)?)",
            r"$\1$",
            s,
        )
        # Wrap bare \operatorname{tg} \alpha or \operatorname{ctg} x
        s = re.sub(
            r"(\\operatorname\{(?:tg|ctg|tan|cot)\}\s*(?:\\[a-zA-Z]+|[a-zA-Z]))",
            r"$\1$",
            s,
        )
        # Wrap scientific notation C = 2\times10^{-6}\,\text{моль/л}
        s = re.sub(
            r"([A-Za-z]\s*=\s*\d+(?:[\.,]\d+)?\s*\\times\s*10\^\{[^\}]*\}(?:\\,[^\s\$]+)?)",
            r"$\1$",
            s,
        )
        final_segments[i] = s

    return "$".join(final_segments)


def sanitize_markdown_and_latex(text: str, language: str = "ru") -> str:
    """Complete sanitization pipeline for any text field in handbook data.

    1. Collapses double backslashes
    2. Replaces decimal commas outside math mode (0{,}5 -> 0,5)
    3. Replaces raw \\ref{...} with 'рисунке ниже'
    4. Replaces markdown bold **...** with <strong>...</strong>
    5. Cleans terminology calques in RU / KZ
    6. Normalizes math delimiters and Cyrillic inside math mode
    """
    if not text:
        return text

    t = str(text)

    # 1. Clean terminology
    t = clean_terminology_calques(t, language=language)

    # 2. Basic text sanitizations
    t = clean_internal_ids(t)
    t = normalize_physical_units(t)
    t = re.sub(r"\\ref\{[^\}]*\}", "рисунке ниже" if language == "ru" else "төмендегі суретте", t)
    t = re.sub(r"[\u4e00-\u9fff]", "", t)  # strip rogue CJK chars

    # 3. Collapse double backslashes
    t = collapse_double_backslashes(t)

    # 4. Repair math delimiters and wrap bare math
    t = repair_unbalanced_math_delimiters(t)

    # 5. Convert markdown bold **text** to <strong>text</strong> (excluding math $)
    # Safe replacement outside $ ... $
    parts = t.split("$")
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r"\*\*([^\*]+)\*\*", r"<strong>\1</strong>", parts[i])
    t = "$".join(parts)

    return t
