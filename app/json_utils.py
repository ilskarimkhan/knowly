"""Utilities for robust JSON parsing with LaTeX escape sanitization and truncation repair."""

import json
from typing import Any

# LaTeX commands starting with collision letters (f, t, b, n, r)
_LATEX_F_COMMANDS = ("frac", "forall", "varphi", "flat")
_LATEX_T_COMMANDS = (
    "tan",
    "text",
    "theta",
    "times",
    "to",
    "tau",
    "tfrac",
    "triangle",
    "tilde",
    "top",
    "tag",
)
_LATEX_B_COMMANDS = (
    "beta",
    "binom",
    "bar",
    "mathbf",
    "mathbb",
    "boldsymbol",
    "bullet",
    "bmod",
    "bigcap",
    "bigcup",
    "big",
    "begin",
)
_LATEX_N_COMMANDS = (
    "neq",
    "nu",
    "nabla",
    "natural",
    "not",
    "nearrow",
    "nwarrow",
    "norm",
    "notin",
)
_LATEX_R_COMMANDS = (
    "rho",
    "rightarrow",
    "Rightarrow",
    "rangle",
    "rad",
    "rfloor",
    "rceil",
    "right",
    "Re",
)


def repair_truncated_json(text: str) -> str:
    """Attempts to safely close truncated JSON strings, objects, and arrays."""
    t = text.strip()
    if not t:
        return "{}"

    in_string = False
    stack: list[str] = []
    i = 0
    n = len(t)

    while i < n:
        c = t[i]
        if c == '"':
            bs = 0
            k = i - 1
            while k >= 0 and t[k] == "\\":
                bs += 1
                k -= 1
            if bs % 2 == 0:
                in_string = not in_string
        elif not in_string:
            if c in ("{", "["):
                stack.append(c)
            elif c == "}" and stack and stack[-1] == "{":
                stack.pop()
            elif c == "]" and stack and stack[-1] == "[":
                stack.pop()
        i += 1

    if in_string:
        t += '"'

    while stack:
        opener = stack.pop()
        if opener == "{":
            t += "}"
        elif opener == "[":
            t += "]"

    return t


def sanitize_json_latex(raw_text: str) -> str:
    """Sanitizes raw JSON from LLM by properly escaping backslashes in LaTeX commands."""
    if not raw_text:
        return raw_text

    # Strip code block fences if present
    cleaned = raw_text.strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[7:]
    elif cleaned.startswith("```"):
        cleaned = cleaned[3:]
    if cleaned.endswith("```"):
        cleaned = cleaned[:-3]
    cleaned = cleaned.strip()

    from app.latex_sanitizer import sanitize_json_latex_preparse

    # 1. Use high-precision regex to escape only unescaped backslashes before LaTeX commands
    pre_escaped = sanitize_json_latex_preparse(cleaned)

    out: list[str] = []
    i = 0
    n = len(pre_escaped)
    in_string = False

    while i < n:
        c = pre_escaped[i]

        if c == '"':
            # Toggle string literal (checking if escaped, and healing unescaped inner quotes!)
            backslashes = 0
            k = i - 1
            while k >= 0 and pre_escaped[k] == "\\":
                backslashes += 1
                k -= 1
            if backslashes % 2 == 0:
                if not in_string:
                    in_string = True
                    out.append(c)
                else:
                    # Peek ahead past whitespace: valid closing quote MUST be followed by :, ,, }, ], or EOF
                    m_look = i + 1
                    while m_look < n and pre_escaped[m_look] in (" ", "\t", "\r", "\n"):
                        m_look += 1
                    if m_look >= n or pre_escaped[m_look] in (":", ",", "}", "]"):
                        in_string = False
                        out.append(c)
                    else:
                        # Unescaped inner quote inside prose (e.g. "Договор "ОСВ-1" подписан") -> escape it!
                        out.append('\\"')
            else:
                out.append(c)
            i += 1
            continue

        if not in_string:
            out.append(c)
            i += 1
            continue

        # We are inside a string literal
        if c != "\\":
            out.append(c)
            i += 1
            continue

        # Look ahead from backslash
        if i + 1 >= n:
            out.append("\\\\")
            i += 1
            continue

        nxt = pre_escaped[i + 1]

        # Case 1: Already escaped backslash \\ -> preserve as is
        if nxt == "\\":
            out.append("\\\\")
            i += 2
            continue

        # Case 2: Escaped quote \" or slash \/
        if nxt in ('"', "/"):
            out.append("\\" + nxt)
            i += 2
            continue

        # Case 3: Check collision control characters: f, t, b, n, r
        tail = pre_escaped[i + 1 :]
        is_latex_collision = False

        if nxt == "f":
            for cmd in _LATEX_F_COMMANDS:
                if tail.startswith(cmd):
                    is_latex_collision = True
                    break
        elif nxt == "t":
            for cmd in _LATEX_T_COMMANDS:
                if tail.startswith(cmd):
                    is_latex_collision = True
                    break
        elif nxt == "b":
            for cmd in _LATEX_B_COMMANDS:
                if tail.startswith(cmd):
                    is_latex_collision = True
                    break
        elif nxt == "n":
            for cmd in _LATEX_N_COMMANDS:
                if tail.startswith(cmd):
                    is_latex_collision = True
                    break
        elif nxt == "r":
            for cmd in _LATEX_R_COMMANDS:
                if tail.startswith(cmd):
                    is_latex_collision = True
                    break
        elif nxt == "u":
            hex_part = tail[1:5]
            if len(hex_part) < 4 or not all(h in "0123456789abcdefABCDEF" for h in hex_part):
                is_latex_collision = True

        if is_latex_collision:
            out.append("\\\\")
            i += 1
            continue

        # Case 4: Standard valid escapes: \n, \t, \r, \b, \f, \uXXXX
        if nxt in ("n", "t", "r", "b", "f", "u"):
            out.append(c)
            i += 1
            continue

        # Case 5: Any other character following \ is an illegal JSON escape
        out.append("\\\\")
        i += 1

    sanitized = "".join(out)
    return repair_truncated_json(sanitized)


def safe_json_loads(raw_text: str) -> Any:
    """Sanitizes raw LLM JSON with LaTeX escapes, repairs truncation, and parses it with json.loads."""
    sanitized = sanitize_json_latex(raw_text)
    return json.loads(sanitized)
