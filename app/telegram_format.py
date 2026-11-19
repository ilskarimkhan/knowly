"""Conservative formatting of AI replies for Telegram, without interpreting HTML."""

import re

_SIMPLE = r"([^{}\n]{1,120})"
_SUBS = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")
_SUPERS = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")

_GREEK_AND_SYMBOLS = {
    "approx": "≈",
    "cdot": "·",
    "times": "×",
    "pm": "±",
    "mp": "∓",
    "leq": "≤",
    "le": "≤",
    "geq": "≥",
    "ge": "≥",
    "neq": "≠",
    "ne": "≠",
    "infty": "∞",
    "to": "→",
    "rightarrow": "→",
    "leftarrow": "←",
    "Delta": "Δ",
    "delta": "δ",
    "alpha": "α",
    "beta": "β",
    "gamma": "γ",
    "omega": "ω",
    "Omega": "Ω",
    "pi": "π",
    "theta": "θ",
    "lambda": "λ",
    "mu": "μ",
    "rho": "ρ",
    "sigma": "σ",
    "phi": "φ",
    "tau": "τ",
    "epsilon": "ε",
    "nu": "ν",
}


def _math(text):
    if not text:
        return ""

    # 1. Russian LaTeX decimal comma and backslash spaces
    text = text.replace("{,}", ",")
    text = re.sub(r"\\\s+", " ", text)

    # 2. LaTeX delimiters
    text = re.sub(r"\\\[(.*?)\\\]", r"\1", text, flags=re.DOTALL)
    text = re.sub(r"\\\((.*?)\\\)", r"\1", text)
    text = re.sub(r"\$\$(.*?)\$\$", r"\1", text, flags=re.DOTALL)

    def math_delimiters(match):
        expression = match.group(2)
        if re.search(r"[=^_\\×+*/√≈≤≥·]", expression) or re.fullmatch(r"[A-Za-z]", expression):
            return expression
        return match.group()

    text = re.sub(r"\$(\$?)([^$\n]+)\$\1", math_delimiters, text)

    # 3. Text / styling wrappers
    text = re.sub(r"\\(?:text|mathrm|mathbf|bm|boldsymbol)\s*\{" + _SIMPLE + r"\}", r"\1", text)
    text = re.sub(r"(?:\\text|\text|\x09ext)\s*\{" + _SIMPLE + r"\}", r"\1", text)

    # 4. Numerical fraction shortcuts
    frac_map = {
        ("1", "2"): "½",
        ("1", "3"): "⅓",
        ("2", "3"): "⅔",
        ("1", "4"): "¼",
        ("3", "4"): "¾",
    }
    for (num, den), sym in frac_map.items():
        text = re.sub(
            r"(?:\\?d?frac|\x0crac)\s*\{" + num + r"\}\s*\{" + den + r"\}",
            sym,
            text,
        )

    # General fractions (support \frac, \dfrac, and bare frac/dfrac emitted by LLMs)
    for _ in range(3):
        text = re.sub(
            r"(?:\\?d?frac|\x0crac)\s*\{([^{}\n]+)\}\s*\{([^{}\n]+)\}", r"(\1)/(\2)", text
        )

    # 5. Square roots (support \sqrt and bare sqrt)
    text = re.sub(r"\\?sqrt\s*\{" + _SIMPLE + r"\}", r"√(\1)", text)
    text = re.sub(r"\\?sqrt\[" + _SIMPLE + r"\]\s*\{" + _SIMPLE + r"\}", r"^\1√(\2)", text)

    # 6. Functions
    text = re.sub(
        r"\\(sin|cos|tan|cot|arcsin|arccos|arctan|ln|log|exp|lim|min|max)\b",
        r"\1",
        text,
    )

    # 7. Delimiters and brackets
    text = re.sub(
        r"\\(left|right|big|Big|bigg|Bigg)[()\[\]{}|.]",
        lambda m: m.group(0)[-1] if m.group(0)[-1] != "." else "",
        text,
    )
    text = re.sub(r"\\[,;:!]|\s*\\quad\s*|\s*\\qquad\s*", " ", text)

    # 8. Greek letters and common math symbols
    text = re.sub(
        r"\\([A-Za-z]+)",
        lambda m: _GREEK_AND_SYMBOLS.get(m.group(1), m.group(0)),
        text,
    )
    text = re.sub(r"(?:\\times|\times|\x09imes)\b", "×", text)
    text = re.sub(r"\\(?:cdot)\b", "·", text)

    # 9. Superscripts and Subscripts
    # Parenthesized exponents like ^(2) -> ²
    text = re.sub(r"\^\(([0-9+-]+)\)", lambda m: m.group(1).translate(_SUPERS), text)
    text = re.sub(r"_\(([0-9+-]+)\)", lambda m: m.group(1).translate(_SUBS), text)

    # Braced exponents like ^{2} -> ²
    text = re.sub(r"\^\{([0-9+-]+)\}", lambda m: m.group(1).translate(_SUPERS), text)
    text = re.sub(r"_\{([0-9+-]+)\}", lambda m: m.group(1).translate(_SUBS), text)

    # General braced exponent/subscript
    text = re.sub(r"\^\{([^}]+)\}", r"^(\1)", text)
    text = re.sub(r"_\{([^}]+)\}", r"_(\1)", text)

    # Bare single digit exponents and subscripts
    text = re.sub(r"\^([0-9])", lambda m: m.group(1).translate(_SUPERS), text)
    text = re.sub(r"(?<=[A-Za-zА-Яа-яα-ωΑ-Ω])\(0\)", "₀", text)
    text = re.sub(
        r"(?<=[A-Za-zА-Яа-яα-ωΑ-Ω])_([0-9]+)", lambda m: m.group(1).translate(_SUBS), text
    )

    # Variable subscripts
    sub_vars = {
        r"_x\b": "ₓ",
        r"_y\b": "ᵧ",
        r"_t\b": "ₜ",
        r"_i\b": "ᵢ",
        r"_n\b": "ₙ",
        r"_max\b": "ₘₐₓ",
        r"_min\b": "ₘᵢₙ",
        r"_\(max\)": "ₘₐₓ",
        r"_\(min\)": "ₘᵢₙ",
    }
    for pat, rep in sub_vars.items():
        text = re.sub(pat, rep, text)

    # Clean up any leftover single slashes before words or standalone
    text = re.sub(r"\\([A-Za-zа-яА-ЯёЁ])", r"\1", text)
    text = re.sub(r"\\(?=\s|[.,;]|$)", "", text)

    # Clean up double spaces
    text = re.sub(r" {2,}", " ", text)
    return text


def format_telegram_html(text: str) -> str:
    """Formats AI response for Telegram HTML mode with rich fonts, bold, italic, and formula pills."""
    import html

    if not text:
        return ""

    # 1. Clean math formulas to Unicode first
    text = _math(text)

    # 2. Extract code blocks and inline code to preserve them from escaping
    placeholders = []

    def repl_pre(m):
        idx = len(placeholders)
        code_content = html.escape(m.group(2).strip())
        lang = m.group(1) or ""
        tag = (
            f'<pre><code class="language-{lang}">{code_content}</code></pre>'
            if lang
            else f"<pre><code>{code_content}</code></pre>"
        )
        placeholders.append(tag)
        return f"___PL_CODE_{idx}___"

    text = re.sub(r"```([a-zA-Z0-9]*)\n?([\s\S]*?)```", repl_pre, text)

    def repl_code(m):
        idx = len(placeholders)
        code_content = html.escape(m.group(1))
        placeholders.append(f"<code>{code_content}</code>")
        return f"___PL_CODE_{idx}___"

    text = re.sub(r"`([^`\n]+)`", repl_code, text)

    # 3. HTML escape remaining plain text
    text = html.escape(text)

    # 4. Convert standalone formula lines to <code>...</code> pills
    lines = text.split("\n")
    new_lines = []
    for line in lines:
        stripped = line.strip()
        is_formula_line = (
            stripped
            and any(op in stripped for op in ("=", "≈", "→", "√", "²", "³"))
            and not stripped.startswith(("#", "-", "•", "*", "___PL_CODE_"))
            and not any(
                w in stripped.lower()
                for w in (
                    "определяется",
                    "из уравнения",
                    "подставляем",
                    "отсюда",
                    "максимальная",
                    "высота",
                    "привет",
                    "при приближённом",
                    "шаг",
                    "вопрос",
                )
            )
        )
        if is_formula_line:
            new_lines.append(f"<code>{stripped}</code>")
        else:
            new_lines.append(line)
    text = "\n".join(new_lines)

    # 5. Bold: **text** -> <b>text</b>
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", text)

    # 6. Italic: _text_ or *text* -> <i>text</i>
    text = re.sub(r"(?<!\w)_([^_]+)_(?!\w)", r"<i>\1</i>", text)
    text = re.sub(r"(?<!\w)\*([^*\n]+)\*(?!\w)", r"<i>\1</i>", text)

    # 7. Restore placeholders
    for idx, tag in enumerate(placeholders):
        text = text.replace(f"___PL_CODE_{idx}___", tag)

    return text


def format_reply(text):
    """Return text and Telegram entities with UTF-16 offsets; no arbitrary HTML."""
    # Preserve code samples exactly, including Markdown punctuation and backslashes.
    parts = re.split(r"(```[\s\S]*?```|`[^`\n]+`)", text)
    parts[::2] = [_math(part) for part in parts[::2]]
    value = "".join(parts)
    output, entities, offset = [], [], 0
    tokens = re.compile(r"(```[\s\S]*?```|`[^`\n]+`|\*\*[^*\n]+\*\*|(?<!\w)_[^_\n]+_(?!\w))")
    for match in tokens.finditer(value):
        prefix = value[offset : match.start()]
        output.append(prefix)
        raw = match.group()
        if raw.startswith("**"):
            label = raw[2:-2]
            start = len("".join(output).encode("utf-16-le")) // 2
            entities.append(
                {"type": "bold", "offset": start, "length": len(label.encode("utf-16-le")) // 2}
            )
            output.append(label)
        elif raw.startswith("_") and raw.endswith("_"):
            label = raw[1:-1]
            start = len("".join(output).encode("utf-16-le")) // 2
            entities.append(
                {"type": "italic", "offset": start, "length": len(label.encode("utf-16-le")) // 2}
            )
            output.append(label)
        else:
            output.append(raw)
        offset = match.end()
    output.append(value[offset:])
    return "".join(output), entities
