"""Conservative formatting of AI replies for Telegram, without interpreting HTML."""

import re

_SIMPLE = r"([^{}\n]{1,120})"
_SUBS = str.maketrans("0123456789+-=()", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎")
_SUPERS = str.maketrans("0123456789+-=()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿ")

_GREEK_AND_SYMBOLS = {
    # Arrows & Logic
    "implies": "⇒",
    "iff": "⇔",
    "Rightarrow": "⇒",
    "Leftarrow": "⇐",
    "Leftrightarrow": "⇔",
    "rightarrow": "→",
    "leftarrow": "←",
    "leftrightarrow": "↔",
    "to": "→",
    "mapsto": "↦",
    "forall": "∀",
    "exists": "∃",
    # Math Operators & Relations
    "approx": "≈",
    "sim": "∼",
    "cong": "≅",
    "equiv": "≡",
    "propto": "∝",
    "cdot": "·",
    "times": "×",
    "div": "÷",
    "pm": "±",
    "mp": "∓",
    "leq": "≤",
    "le": "≤",
    "geq": "≥",
    "ge": "≥",
    "neq": "≠",
    "ne": "≠",
    "infty": "∞",
    "partial": "∂",
    "nabla": "∇",
    "sum": "∑",
    "prod": "∏",
    "int": "∫",
    "sqrt": "√",
    "in": "∈",
    "notin": "∉",
    "subset": "⊂",
    "cup": "∪",
    "cap": "∩",
    "perp": "⊥",
    "parallel": "∥",
    "angle": "∠",
    "degree": "°",
    "circ": "°",
    "ast": "*",
    "star": "⋆",
    # Greek uppercase
    "Delta": "Δ",
    "Gamma": "Γ",
    "Lambda": "Λ",
    "Omega": "Ω",
    "Phi": "Φ",
    "Pi": "Π",
    "Psi": "Ψ",
    "Sigma": "Σ",
    "Theta": "Θ",
    "Xi": "Ξ",
    # Greek lowercase
    "alpha": "α",
    "beta": "β",
    "gamma": "γ",
    "delta": "δ",
    "epsilon": "ε",
    "varepsilon": "ε",
    "zeta": "ζ",
    "eta": "η",
    "theta": "θ",
    "vartheta": "ϑ",
    "iota": "ι",
    "kappa": "κ",
    "lambda": "λ",
    "mu": "μ",
    "nu": "ν",
    "xi": "ξ",
    "pi": "π",
    "varpi": "ϖ",
    "rho": "ρ",
    "varrho": "ϱ",
    "sigma": "σ",
    "varsigma": "ς",
    "tau": "τ",
    "upsilon": "υ",
    "phi": "φ",
    "varphi": "φ",
    "chi": "χ",
    "psi": "ψ",
    "omega": "ω",
}


def _math(text):
    if not text:
        return ""

    # 0. Normalize multiple backslashes (e.g. \\frac -> \frac)
    text = re.sub(r"\\{2,}", r"\\", text)

    # 1. Russian LaTeX decimal comma and backslash spaces
    text = text.replace("{,}", ",")
    text = re.sub(r"\\\s+", " ", text)
    text = re.sub(r"(?<=\d)\s*,\s*(?=\d)", ",", text)

    # 2. LaTeX delimiters
    text = re.sub(r"\\\[(.*?)\\\]", r"\1", text, flags=re.DOTALL)
    text = re.sub(r"\\\((.*?)\\\)", r"\1", text)
    text = re.sub(r"\$\$(.*?)\$\$", r"\1", text, flags=re.DOTALL)

    def math_delimiters(match):
        expression = match.group(2)
        if re.search(r"[=^_\\×+*/√≈≤≥·⇒→]", expression) or re.fullmatch(r"[A-Za-z]", expression):
            return expression
        return match.group()

    text = re.sub(r"\$(\$?)([^$\n]+)\$\1", math_delimiters, text)

    # 3. Text / styling wrappers
    text = re.sub(
        r"\\*(?:text|mathrm|mathbf|bm|boldsymbol|operatorname)\s*\{" + _SIMPLE + r"\}",
        r"\1",
        text,
    )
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
            r"(?:\\*d?frac|\x0crac)\s*\{" + num + r"\}\s*\{" + den + r"\}",
            sym,
            text,
        )

    # General fractions (support \frac, \dfrac, and bare frac/dfrac emitted by LLMs)
    for _ in range(3):
        text = re.sub(
            r"(?:\\*d?frac|\x0crac)\s*\{([^{}\n]+)\}\s*\{([^{}\n]+)\}", r"(\1)/(\2)", text
        )

    # 5. Square roots (support \sqrt and bare sqrt)
    text = re.sub(r"\\*sqrt\s*\{" + _SIMPLE + r"\}", r"√(\1)", text)
    text = re.sub(r"\\*sqrt\[" + _SIMPLE + r"\]\s*\{" + _SIMPLE + r"\}", r"^\1√(\2)", text)

    # 6. Functions
    text = re.sub(
        r"\\*(sin|cos|tan|cot|arcsin|arccos|arctan|ln|log|exp|lim|min|max)\b",
        r"\1",
        text,
    )

    # 7. Delimiters and brackets
    text = re.sub(
        r"\\*(left|right|big|Big|bigg|Bigg)[()\[\]{}|.]",
        lambda m: m.group(0)[-1] if m.group(0)[-1] != "." else "",
        text,
    )
    text = re.sub(r"\\+[,;:!]|\s*\\*quad\s*|\s*\\*qquad\s*|\s*\\*enspace\s*", " ", text)

    # 8. Greek letters, logic arrows, and common math symbols
    text = re.sub(
        r"\\([A-Za-z]+)",
        lambda m: _GREEK_AND_SYMBOLS.get(m.group(1), m.group(1)),
        text,
    )
    text = re.sub(r"(?:\\*times|\times|\x09imes)\b", "×", text)
    text = re.sub(r"\\*cdot\b", "·", text)

    # Vectors
    text = re.sub(r"\\*vec\{([A-Za-z])\}", r"\1⃗", text)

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
        r"_z\b": "₂",
        r"_t\b": "ₜ",
        r"_i\b": "ᵢ",
        r"_k\b": "ₖ",
        r"_n\b": "ₙ",
        r"_m\b": "ₘ",
        r"_p\b": "ₚ",
        r"_max\b": "ₘₐₓ",
        r"_min\b": "ₘᵢₙ",
        r"_\(max\)": "ₘₐₓ",
        r"_\(min\)": "ₘᵢₙ",
        r"_\(0\)": "₀",
        r"_0\b": "₀",
        r"_1\b": "₁",
        r"_2\b": "₂",
        r"_3\b": "₃",
        r"_\(тр\)": "_тр",
        r"_\(тяж\)": "_тяж",
        r"_\(упр\)": "_упр",
        r"_\(арх\)": "_арх",
        r"_\{тр\}": "_тр",
        r"_\{тяж\}": "_тяж",
        r"_\{упр\}": "_упр",
        r"_\{арх\}": "_арх",
        r"_\{пот\}": "_пот",
        r"_\{кин\}": "_кин",
    }
    for pat, rep in sub_vars.items():
        text = re.sub(pat, rep, text)

    # Strip any remaining backslashes
    text = text.replace("\\", "")

    # Clean up double spaces
    text = re.sub(r" {2,}", " ", text)
    return text


def format_telegram_html(text: str) -> str:
    """Formats AI response for Telegram HTML mode with rich fonts, bold, italic, blockquotes, and formula pills."""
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
        return f"§§PLCODE{idx}§§"

    text = re.sub(r"```([a-zA-Z0-9]*)\n?([\s\S]*?)```", repl_pre, text)

    def repl_code(m):
        idx = len(placeholders)
        code_content = html.escape(m.group(1))
        placeholders.append(f"<code>{code_content}</code>")
        return f"§§PLCODE{idx}§§"

    text = re.sub(r"`([^`\n]+)`", repl_code, text)

    # 2b. Extract safe Markdown links [label](https://...) BEFORE html.escape
    def repl_link(m):
        url_txt = m.group(2).strip()
        if not url_txt.startswith(("https://", "http://")):
            return m.group(0)
        idx = len(placeholders)
        label_txt = html.escape(m.group(1).strip() or url_txt)
        safe_url = html.escape(url_txt, quote=True)
        placeholders.append(f'<a href="{safe_url}">{label_txt}</a>')
        return f"§§PLCODE{idx}§§"

    text = re.sub(r"\[([^\]\n]{1,140})\]\((https?://[^\s)\n]+)\)", repl_link, text)

    # 2c. Normalize Markdown headings & unordered list bullets before italic parsing
    text = re.sub(
        r"^#{1,4}\s+(.+?)\s*$",
        lambda m: f"**{m.group(1).strip('* ').strip()}**",
        text,
        flags=re.MULTILINE,
    )
    text = re.sub(r"^[ \t]*[-*]\s+", "• ", text, flags=re.MULTILINE)

    # 3. HTML escape remaining plain text
    text = html.escape(text)

    # 4. Support Blockquotes: convert > line to <blockquote>...</blockquote>
    lines = text.split("\n")
    in_quote = False
    quote_buf = []
    processed_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("&gt;"):
            quote_content = stripped.removeprefix("&gt;").strip()
            quote_buf.append(quote_content)
            in_quote = True
        else:
            if in_quote:
                processed_lines.append(f"<blockquote>{chr(10).join(quote_buf)}</blockquote>")
                quote_buf = []
                in_quote = False
            processed_lines.append(line)
    if in_quote:
        processed_lines.append(f"<blockquote>{chr(10).join(quote_buf)}</blockquote>")
    text = "\n".join(processed_lines)

    # 5. Convert standalone formula lines to <code>...</code> pills
    lines = text.split("\n")
    new_lines = []
    for line in lines:
        stripped = line.strip()
        word_count = len([w for w in stripped.split() if w.isalpha()])
        is_formula_line = (
            stripped
            and any(
                op in stripped for op in ("=", "≈", "⇒", "→", "√", "²", "³", "·", "≤", "≥", "≠")
            )
            and not stripped.startswith(("#", "-", "•", "*", "§§PLCODE", "<blockquote>", "<pre>"))
            and word_count <= 4
        )
        if is_formula_line:
            new_lines.append(f"<code>{stripped}</code>")
        else:
            new_lines.append(line)
    text = "\n".join(new_lines)

    # 6. Underline: __text__ -> <u>text</u>
    text = re.sub(r"__([^_\n]+)__", r"<u>\1</u>", text)

    # 7. Strikethrough: ~~text~~ -> <s>text</s>
    text = re.sub(r"~~([^~\n]+)~~", r"<s>\1</s>", text)

    # 8. Bold: **text** -> <b>text</b>
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", text)

    # 9. Italic: _text_ or *text* -> <i>text</i>
    text = re.sub(r"(?<!\w)_([^_]+)_(?!\w)", r"<i>\1</i>", text)
    text = re.sub(r"(?<!\w)\*([^*\n]+)\*(?!\w)", r"<i>\1</i>", text)

    # 10. Restore placeholders
    for idx, tag in enumerate(placeholders):
        text = text.replace(f"§§PLCODE{idx}§§", tag)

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
