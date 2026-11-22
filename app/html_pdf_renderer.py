"""app/html_pdf_renderer.py - Publishing-Grade HTML + Jinja2 + KaTeX + Playwright PDF Engine.

Generates pixel-perfect academic study handbooks with KaTeX mathematical typography,
dynamic running headers/footers, and clean page-break mechanics.
"""

from __future__ import annotations

import base64
import os
import re
from typing import Any

from jinja2 import Environment, FileSystemLoader

from app.handbook_i18n import get_i18n_strings

_TEMPLATES_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "templates"))
_KATEX_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "static", "katex"))


def format_points(n: int, lang: str = "ru") -> str:
    """Grammatically correct formatting of points/marks in Russian and Kazakh.

    RU: 1 балл, 2 балла, 5 баллов, 11 баллов, 21 балл.
    KZ: 1 балл, 2 балл, 5 балл (no plural declension in Kazakh numerical phrases).
    """
    clean_lang = (lang or "ru").lower().strip()
    if clean_lang == "kz":
        return f"{n} балл"

    abs_n = abs(int(n))
    rem100 = abs_n % 100
    rem10 = abs_n % 10

    if 11 <= rem100 <= 19:
        word = "баллов"
    elif rem10 == 1:
        word = "балл"
    elif 2 <= rem10 <= 4:
        word = "балла"
    else:
        word = "баллов"

    return f"{n} {word}"


_CYRILLIC_RE = re.compile(r"[а-яА-ЯёЁәіңғүұқөһӘІҢҒҮҰҚӨҺ]")


def normalize_latex_for_katex(text: Any) -> str:
    """Normalizes raw LaTeX delimiters, fixes broken brackets, and wraps bare formulas for KaTeX."""
    if not text:
        return ""
    t = str(text).strip()
    if not t:
        return ""

    # Convert \\[ ... \\] to $$ ... $$ and \\( ... \\) to $ ... $
    t = re.sub(r"\\\[(.*?)\\\]", r"$$\1$$", t, flags=re.DOTALL)
    t = re.sub(r"\\\((.*?)\\\)", r"$\1$", t, flags=re.DOTALL)
    t = re.sub(r"\\+$", "", t).strip()

    # Protect display math $$...$$
    display_blocks: list[str] = []

    def _save_display(m: re.Match) -> str:
        content = m.group(0)[2:-2].strip()
        diff = content.count("{") - content.count("}")
        if diff > 0:
            content += "}" * diff
        display_blocks.append(f"$${content}$$")
        return f"__DISPLAY_MATH_{len(display_blocks) - 1}__"

    t = re.sub(r"\$\$.*?\$\$", _save_display, t, flags=re.DOTALL)

    # Fix unclosed curly braces inside inline math $...$
    def _fix_inline_braces(m: re.Match) -> str:
        content = m.group(1)
        diff = content.count("{") - content.count("}")
        if diff > 0:
            content += "}" * diff
        return f"${content}$"

    t = re.sub(r"(?<!\$)\$(?!\$)(.*?)(?<!\$)\$(?!\$)", _fix_inline_braces, t, flags=re.DOTALL)

    # If text is pure standalone formula without Cyrillic letters and contains \ without $:
    if not _CYRILLIC_RE.search(t) and "\\" in t and "$" not in t:
        t = f"${t}$"

    # If there is an odd number of $ left, auto-close it
    unescaped_dollars = len(re.findall(r"(?<!\\)\$", t))
    if unescaped_dollars % 2 != 0:
        last_d = t.rfind("$")
        tail = t[last_d + 1 :]
        diff = tail.count("{") - tail.count("}")
        if diff > 0:
            t += "}" * diff
        t += "$"

    # Wrap bare \frac and \sqrt outside of math mode into $...$
    parts = re.split(r"(\$.*?\$)", t, flags=re.DOTALL)
    new_parts: list[str] = []
    for part in parts:
        if part.startswith("$"):
            new_parts.append(part)
        else:
            p = re.sub(
                r"(\\(?:d?frac\{[^{}]*\}\{[^{}]*\}|sqrt\{[^{}]*\}|sqrt\[[^{}]*\]\{[^{}]*\}))",
                r"$\1$",
                part,
            )
            new_parts.append(p)
    t = "".join(new_parts)

    # Restore display blocks
    for idx, block in enumerate(display_blocks):
        t = t.replace(f"__DISPLAY_MATH_{idx}__", block)

    return t


def format_math_block(val: Any) -> str:
    """Formats a display math block, ensuring exactly one clean $$...$$ wrapper without nested dollars or unclosed braces."""
    if not val:
        return ""
    s = str(val).strip()
    if not s:
        return ""
    # Strip any outer delimiters: $$, $, \[, \]
    if s.startswith("$$") and s.endswith("$$") and len(s) >= 4:
        s = s[2:-2].strip()
    elif s.startswith("$") and s.endswith("$") and len(s) >= 2:
        s = s[1:-1].strip()
    elif s.startswith(r"\[") and s.endswith(r"\]") and len(s) >= 4:
        s = s[2:-2].strip()
    elif s.startswith(r"\(") and s.endswith(r"\)") and len(s) >= 4:
        s = s[2:-2].strip()
    # Strip trailing dangling backslashes
    s = re.sub(r"\\+$", "", s).strip()
    # Remove any stray inner dollars that would break KaTeX math mode
    s = s.replace("$", "")
    # Fix unclosed braces
    diff = s.count("{") - s.count("}")
    if diff > 0:
        s += "}" * diff
    return f"$${s}$$"


def format_table_cell(cell: Any) -> str:
    """Formats a table cell, auto-wrapping LaTeX expressions in math delimiters."""
    if not cell:
        return ""
    s = str(cell).strip()
    if not s:
        return ""
    if "\\" in s and "$" not in s:
        diff = s.count("{") - s.count("}")
        if diff > 0:
            s += "}" * diff
        return f"${s}$"
    return normalize_latex_for_katex(s)


def format_key_answer(ans: Any) -> str:
    """Formats self-check and exam answers, ensuring formulas are enclosed in KaTeX math mode."""
    if not ans:
        return ""
    s = str(ans).strip()
    if not s:
        return ""
    if "\\" in s and "$" not in s:
        diff = s.count("{") - s.count("}")
        if diff > 0:
            s += "}" * diff
        return f"${s}$"
    return normalize_latex_for_katex(s)


def build_jinja_env() -> Environment:
    """Builds configured Jinja2 environment with custom academic filters."""
    env = Environment(
        loader=FileSystemLoader(_TEMPLATES_DIR),
        autoescape=False,
    )
    env.filters["format_points"] = format_points
    env.filters["normalize_latex"] = normalize_latex_for_katex
    env.filters["format_math_block"] = format_math_block
    env.filters["format_table_cell"] = format_table_cell
    env.filters["format_key_answer"] = format_key_answer
    return env


async def render_handbook_pdf_playwright(
    handbook_data: dict[str, Any],
    cover_image_bytes: bytes | None = None,
    chapter_figures_bytes: dict[int, tuple[str, bytes]] | None = None,
    language: str = "ru",
) -> bytes:
    """Renders complete handbook using HTML, Jinja2, KaTeX and Playwright (Chromium/Edge).

    Args:
        handbook_data: Dictionary conforming to full handbook structure.
        cover_image_bytes: Optional PNG bytes for cover overview diagram.
        chapter_figures_bytes: Map of chapter_num -> (caption, png_bytes).
        language: 'ru' or 'kz'.

    Returns:
        High-DPI PDF bytes.
    """
    from playwright.async_api import async_playwright

    clean_lang = (language or "ru").lower().strip()
    i18n = get_i18n_strings(clean_lang)

    # Base64 encode images
    cover_b64 = base64.b64encode(cover_image_bytes).decode("ascii") if cover_image_bytes else None

    # Enrich chapters with figures and numbering
    chapters = handbook_data.get("chapters", [])
    fig_counter = 1
    for chap in chapters:
        c_num = chap.get("chapter_num", 1)
        if chapter_figures_bytes and c_num in chapter_figures_bytes:
            cap, bts = chapter_figures_bytes[c_num]
            clean_cap = re.sub(
                r"^(?:рис(?:унок)?|сурет)\s*\d*\s*[:.]\s*", "", cap, flags=re.IGNORECASE
            ).strip()
            chap["figure_b64"] = base64.b64encode(bts).decode("ascii")
            chap["figure_caption"] = clean_cap
            chap["figure_label"] = (
                f"Рис. {fig_counter}" if clean_lang == "ru" else f"Сурет {fig_counter}"
            )
            fig_counter += 1

    # Extract all self-check keys for the appendix
    all_self_check_keys = []
    for chap in chapters:
        c_num = chap.get("chapter_num", 1)
        for sc in chap.get("self_check", []):
            all_self_check_keys.append(
                {
                    "chapter_num": c_num,
                    "id": sc.get("id", ""),
                    "answer": sc.get("answer", ""),
                }
            )

    env = build_jinja_env()
    template = env.get_template("handbook.html")

    doc_title = handbook_data.get("title", "Оқулық")
    doc_subject = handbook_data.get("subject", "Математика")
    doc_standard = handbook_data.get(
        "curriculum_standard",
        "ҚР Оқу-ағарту министрлігінің мемлекеттік стандарты (НЗМ / БИЛ бейіні)"
        if clean_lang == "kz"
        else "Государственный стандарт Минпросвещения РК (профиль НИШ / БИЛ)",
    )

    rendered_html = template.render(
        title=doc_title,
        subtitle=handbook_data.get("subtitle", ""),
        subject=doc_subject,
        grade=handbook_data.get("grade", 10),
        language=clean_lang,
        academic_standard=doc_standard,
        cover_image_b64=cover_b64,
        study_tips=handbook_data.get("study_tips", []),
        spec_map=handbook_data.get("spec_map", []),
        chapters=chapters,
        exam=handbook_data.get("exam"),
        exam_title=handbook_data.get(
            "exam_title",
            f"Тренировочный вариант СОЧ по теме «{doc_title}»"
            if clean_lang == "ru"
            else f"«{doc_title}» бойынша 1-тоқсандық ТЖБ бақылау нұсқасы",
        ),
        all_self_check_keys=all_self_check_keys,
        formula_sheet=handbook_data.get("formula_sheet", []),
        glossary=handbook_data.get("glossary", []),
        i18n=i18n,
    )

    # Native running header and footer templates (LaTeX/Cambridge academic style)
    prep_label = "ТЖБ-ға дайындық" if clean_lang == "kz" else "Подготовка к СОЧ"
    grade_val = handbook_data.get("grade", 10)
    course_name = f"{doc_subject} {grade_val} · {prep_label}"

    header_html = f"""<div style="font-size: 8pt; font-family: 'PT Sans', 'Noto Sans', 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; color: #64748b; width: 100%; display: flex; justify-content: space-between; padding: 0 16mm; border-bottom: 0.5pt solid #CBD5E1; padding-bottom: 3px;">
        <span style="font-weight: 600; color: #1E293B;">{course_name}</span>
        <span style="color: #64748B;">{doc_title}</span>
    </div>"""

    footer_html = """<div style="font-size: 8.5pt; font-family: 'PT Sans', 'Noto Sans', 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; color: #64748b; width: 100%; text-align: center; padding-top: 2px;">
        <span class="pageNumber"></span>
    </div>"""

    async with async_playwright() as p:
        browser = None
        for channel in ["msedge", "chrome", None]:
            try:
                browser = await p.chromium.launch(channel=channel, headless=True)
                break
            except Exception:
                continue

        if not browser:
            raise RuntimeError("Could not launch Chromium/Edge via Playwright")

        page = await browser.new_page()

        # Load content into page
        await page.set_content(rendered_html)

        # Inject local KaTeX CSS and JS files
        css_path = os.path.join(_KATEX_DIR, "katex.min.css")
        js_path = os.path.join(_KATEX_DIR, "katex.min.js")
        auto_js_path = os.path.join(_KATEX_DIR, "contrib", "auto-render.min.js")
        mhchem_js_path = os.path.join(_KATEX_DIR, "contrib", "mhchem.min.js")

        if os.path.exists(css_path):
            await page.add_style_tag(path=css_path)
        if os.path.exists(js_path):
            await page.add_script_tag(path=js_path)
        if os.path.exists(mhchem_js_path):
            await page.add_script_tag(path=mhchem_js_path)
        if os.path.exists(auto_js_path):
            await page.add_script_tag(path=auto_js_path)

        # Execute KaTeX auto-render across all elements
        await page.evaluate("""() => {
            if (typeof renderMathInElement === 'function') {
                renderMathInElement(document.body, {
                    delimiters: [
                        {left: '$$', right: '$$', display: true},
                        {left: '$', right: '$', display: false}
                    ],
                    throwOnError: false
                });
            }
        }""")

        # Wait for all web fonts and KaTeX symbols to settle
        await page.evaluate("() => document.fonts.ready")

        pdf_bytes = await page.pdf(
            format="A4",
            print_background=True,
            display_header_footer=True,
            header_template=header_html,
            footer_template=footer_html,
            margin={"top": "18mm", "bottom": "16mm", "left": "16mm", "right": "16mm"},
        )

        await browser.close()

    # Redact running header and page number from cover page (Page 1) to ensure pristine cover
    try:
        import pymupdf

        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        if len(doc) > 0:
            p1 = doc[0]
            w, h = p1.rect.width, p1.rect.height
            top_rect = pymupdf.Rect(0, 0, w, 18 * 72 / 25.4)
            bottom_rect = pymupdf.Rect(0, h - 16 * 72 / 25.4, w, h)
            p1.add_redact_annot(top_rect)
            p1.add_redact_annot(bottom_rect)
            p1.apply_redactions()
            pdf_bytes = doc.tobytes(deflate=True)
        doc.close()
    except Exception as e:
        import logging

        logging.getLogger(__name__).warning("Cover header redaction skipped: %s", e)

    return pdf_bytes
