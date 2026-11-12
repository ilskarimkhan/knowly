"""Conservative formatting of AI replies for Telegram, without interpreting HTML."""

import re

_SIMPLE = r"([^{}\n]{1,120})"
_SUBS = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")
_SUPERS = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")


def _math(text):
    # Some models emit JSON escapes such as \f in a LaTeX command. Repair only
    # recognizable commands with their arguments; ordinary tabs are preserved.
    text = re.sub(
        r"(?:\\frac|\x0crac)\s*\{" + _SIMPLE + r"\}\s*\{" + _SIMPLE + r"\}", r"(\1)/(\2)", text
    )
    text = re.sub(r"(?:\\text|\text)\s*\{" + _SIMPLE + r"\}", r"\1", text)
    text = re.sub(r"(?:\\times|\times)\b", "×", text)
    text = re.sub(r"\\(?:cdot)\b", "·", text)
    text = text.replace("\\(", "").replace("\\)", "").replace("\\[", "").replace("\\]", "")

    def math_delimiters(match):
        expression = match.group(2)
        if re.search(r"[=^_\\×+*/]", expression) or re.fullmatch(r"[A-Za-z]", expression):
            return expression
        return match.group()

    text = re.sub(r"\$(\$?)([^$\n]+)\$\1", math_delimiters, text)
    text = re.sub(r"(?<=[A-Za-z])_([0-9]+)\b", lambda m: m.group(1).translate(_SUBS), text)
    text = re.sub(r"\^\{?(-?\d+)\}?", lambda m: m.group(1).translate(_SUPERS), text)
    return text


def format_reply(text):
    """Return text and Telegram entities with UTF-16 offsets; no arbitrary HTML."""
    # Preserve code samples exactly, including Markdown punctuation and backslashes.
    parts = re.split(r"(```[\s\S]*?```|`[^`\n]+`)", text)
    parts[::2] = [_math(part) for part in parts[::2]]
    value = "".join(parts)
    output, entities, offset = [], [], 0
    tokens = re.compile(r"(```[\s\S]*?```|`[^`\n]+`|\*\*[^*\n]+\*\*)")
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
        else:
            output.append(raw)
        offset = match.end()
    output.append(value[offset:])
    return "".join(output), entities
