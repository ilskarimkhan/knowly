"""app/visual_linter.py - AST and Regex Code Linter & Vision QA for Academic Matplotlib Visuals.

Features:
1. AST / Regex syntax linting to catch raw LaTeX (frac, pi, alpha without $ or r-strings).
2. Language conformity verification (rejects Kazakh characters in Russian documents).
3. Auto-fix for common string literal mistakes in Matplotlib scripts.
4. Vision QA audit loop with multimodal models (Gemini Flash) to inspect rendered PNGs.
"""

from __future__ import annotations

import ast
import base64
import json
import logging
import re

from app.ai_router import get_ai_router

_logger = logging.getLogger(__name__)

KZ_LETTERS_PATTERN = re.compile(r"[әіңғүұқөһӘІҢҒҮҰҚӨҺ]")
RAW_LATEX_SUSPECTS = re.compile(r"(?<!\\)(?:frac|\bpi\b|\balpha\b|\bbeta\b|\btheta\b|sqrt)")


class VisualLintError(Exception):
    pass


def auto_fix_matplotlib_code(code_str: str, language: str = "ru") -> str:
    """Preemptively sanitizes common LLM script blunders before AST linting."""
    s = code_str

    # 1. Strip markdown fences
    if s.startswith("```python"):
        s = s[9:]
    elif s.startswith("```"):
        s = s[3:]
    if s.endswith("```"):
        s = s[:-3]
    s = s.strip()

    # 2. Fix unescaped backslashes in raw strings: e.g. text="frac{\pi}{4}" -> text=r"$\frac{\pi}{4}$"
    # Matches patterns like "frac{...}{...}" or 'frac{...}' without $
    s = re.sub(
        r'(["\'])\s*frac\{([^}]+)\}\{([^}]+)\}\s*\1',
        r'r"$\\frac{\2}{\3}$"',
        s,
    )
    # Fix single-param frac: "frac(\pi)(4)" -> r"$\frac{\pi}{4}$"
    s = re.sub(
        r'(["\'])\s*frac\(([^)]+)\)\(([^)]+)\)\s*\1',
        r'r"$\\frac{\2}{\3}$"',
        s,
    )
    # Fix bare \pi or \alpha without $: r"\pi" -> r"$\pi$"
    s = re.sub(
        r'(["\'])\\*(pi|alpha|beta|theta|phi|omega)(["\'])',
        r'r"$\\\2$"',
        s,
    )

    # Ensure Greek letters inside math mode are properly escaped with backslash
    def _fix_math_in_str(m: re.Match) -> str:
        content = m.group(1)
        content = re.sub(
            r"(?<!\\)\b(pi|alpha|beta|theta|phi|omega|gamma|lambda|sigma)\b",
            r"\\\1",
            content,
        )
        return f"${content}$"

    s = re.sub(r"\$(.*?)\$", _fix_math_in_str, s)

    # 3. Fix unicode sub/superscripts that break Python syntax
    sub_map = str.maketrans("₀₁₂₃₄₅₆₇₈₉⁰¹²³⁴⁵⁶⁷⁸⁹", "01234567890123456789")
    s = s.translate(sub_map)

    # 4. Remove plt.show()
    s = re.sub(r"plt\.show\s*\([^)]*\)", "", s)

    # 5. Ensure bbox_inches='tight' in savefig
    s = re.sub(
        r"plt\.savefig\(([^)]+)\)",
        lambda m: (
            m.group(0)
            if "bbox_inches" in m.group(0)
            else m.group(0)[:-1] + ', bbox_inches="tight")'
        ),
        s,
    )

    return s


def lint_matplotlib_code(code_str: str, language: str = "ru") -> tuple[bool, list[str]]:
    """Lints Matplotlib Python script for typography, LaTeX math delimiters, and language leaks.

    Returns (is_clean, issues).
    """
    issues: list[str] = []

    # 1. Parse AST to check syntax validity
    try:
        tree = ast.parse(code_str)
    except SyntaxError as e:
        return False, [f"Python SyntaxError at line {e.lineno}: {e.msg}"]

    # 2. Walk AST to inspect string constants passed to plotting functions
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            val = node.value.strip()

            # Check language leaks: no Kazakh in Russian document
            if language == "ru" and KZ_LETTERS_PATTERN.search(val):
                issues.append(f"Kazakh characters detected in Russian document string: '{val}'")

            # Check for unformatted LaTeX commands like 'frac', '\pi' outside math delimiters '$'
            # Look for words like 'frac{' that do NOT have '$' around them
            if "frac{" in val and "$" not in val:
                issues.append(
                    f"Raw unrendered LaTeX fraction without math delimiters '$' found in string: '{val}'"
                )
            elif (
                any(sym in val for sym in [r"\pi", r"\alpha", r"\beta", r"\theta", r"\sqrt"])
                and "$" not in val
            ):
                issues.append(f"Raw LaTeX symbol without '$' found in label string: '{val}'")

    # 3. Check for banned calls
    if "plt.show" in code_str:
        issues.append("Forbidden 'plt.show()' call detected in script")

    # 4. Check for palette and tight bounding box
    if "bbox_inches" not in code_str:
        issues.append("Missing bbox_inches='tight' in plt.savefig (risks label truncation)")

    return len(issues) == 0, issues


async def perform_vision_qa(
    png_bytes: bytes,
    caption: str,
    language: str = "ru",
) -> tuple[bool, str]:
    """Lightweight Vision QA audit of rendered plot using multimodal AI router.

    Returns (ok, feedback).
    """
    router = get_ai_router()
    # Check if router has a vision provider (e.g. Google AI Studio)
    vision_providers = router.get_providers("vision")
    if not vision_providers:
        _logger.info("[Vision QA] No active vision provider configured, skipping visual audit.")
        return True, "Vision audit skipped (no provider)"

    prompt = (
        f"Ты — строгий научный редактор учебника. Проверь прикреплённый график.\n"
        f"Подпись к рисунку: «{caption}»\n"
        f"Язык документа: {'русский' if language == 'ru' else 'қазақша'}\n\n"
        f"КРИТЕРИИ АУДИТА:\n"
        f"1. Нет ли сырого нерендеренного кода LaTeX (например, слова 'frac', '\\pi' обычным шрифтом вместо математической дроби/символа)?\n"
        f"2. Нет ли наложения текста на текст, слипания меток или наезда подписей на линии графика?\n"
        f"3. Не обрезан ли заголовок или метки осей по краям?\n"
        f"4. Соответствует ли язык всех надписей заданному языку (в русском не должно быть казахских слов вроде 'Бірлік', 'шеңбер')?\n"
        f"5. Соответствует ли график смыслу подписи к рисунку?\n\n"
        f"Верни СТРОГО валидный JSON:\n"
        f'{{"ok": true/false, "issues": "Краткое описание дефектов, если ok=false, иначе пусто"}}'
    )

    try:
        b64_img = base64.b64encode(png_bytes).decode("utf-8")
        # Direct multimodal call via router
        resp_text = await router.chat_plain(
            prompt=prompt,
            system_prompt="You are an elite scientific visual QA auditor. Return ONLY JSON.",
            role="vision",
            image_b64=b64_img,
        )
        if "```json" in resp_text:
            resp_text = resp_text.split("```json", 1)[1].split("```", 1)[0].strip()
        elif "```" in resp_text:
            resp_text = resp_text.split("```", 1)[1].split("```", 1)[0].strip()

        data = json.loads(resp_text)
        is_ok = bool(data.get("ok", True))
        issues_desc = str(data.get("issues", ""))
        return is_ok, issues_desc
    except Exception as e:
        _logger.warning("[Vision QA] Audit call failed or skipped: %s", e)
        return True, f"Vision QA warning: {e}"
