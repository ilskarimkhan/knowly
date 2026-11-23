"""app/html_pdf_renderer.py - Publishing-Grade HTML + Jinja2 + KaTeX + Playwright PDF Engine.

Generates pixel-perfect academic study handbooks with KaTeX mathematical typography,
dynamic running headers/footers, and clean page-break mechanics.
"""

from __future__ import annotations

import base64
import logging
import os
import re
from typing import Any

from jinja2 import Environment, FileSystemLoader

from app.handbook_i18n import get_i18n_strings

_logger = logging.getLogger(__name__)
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

    # Clean raw LaTeX references, CJK leaks, and convert markdown bold
    t = re.sub(r"\\ref\{[^{}]*\}", "рисунке ниже", t)
    t = t.replace("полупр差ом", "полуразностью").replace("差", "разностью")
    t = re.sub(r"\*\*(.*?)\*\*", r"<strong>\1</strong>", t)

    # Convert \\[ ... \\] to $$ ... $$ and \\( ... \\) to $ ... $
    t = re.sub(r"\\\[(.*?)\\\]", r"$$\1$$", t, flags=re.DOTALL)
    t = re.sub(r"\\\((.*?)\\\)", r"$\1$", t, flags=re.DOTALL)
    t = re.sub(r"\\+$", "", t).strip()

    # Protect display math $$...$$
    display_blocks: list[str] = []

    def _save_display(m: re.Match) -> str:
        content = m.group(0)[2:-2].strip().replace("$", "")
        diff = content.count("{") - content.count("}")
        if diff > 0:
            content += "}" * diff
        display_blocks.append(f"$${content}$$")
        return f"__DISPLAY_MATH_{len(display_blocks) - 1}__"

    t = re.sub(r"\$\$.*?\$\$", _save_display, t, flags=re.DOTALL)

    # Preemptively repair common broken fraction syntax from LLM output
    # e.g. \frac{3}\pi}{2} -> \frac{3\pi}{2}, \frac{}\pi}{2} -> \frac{\pi}{2}
    t = re.sub(r"\\frac\{(\d+)\}\\*([a-zA-Z]+)\}", r"\\frac{\1\\\2}", t)
    t = re.sub(r"\\frac\{\}\s*\\*([a-zA-Z0-9]+)\}", r"\\frac{\\\1}", t)

    # Fix unclosed curly braces inside existing inline math $...$ and strip accidental inner dollars
    def _fix_inline_braces(m: re.Match) -> str:
        content = m.group(1).replace("$", "")
        diff = content.count("{") - content.count("}")
        if diff > 0:
            content += "}" * diff
        return f"${content}$"

    t = re.sub(r"(?<!\$)\$(?!\$)(.*?)(?<!\$)\$(?!\$)", _fix_inline_braces, t, flags=re.DOTALL)

    # If text is pure standalone formula without Cyrillic letters and contains \ without $:
    if not _CYRILLIC_RE.search(t) and "\\" in t and "$" not in t:
        t = f"${t}$"

    # If there is an odd number of $ left, auto-close or repair dangling closing dollar
    unescaped_dollars = len(re.findall(r"(?<!\\)\$", t))
    if unescaped_dollars % 2 != 0:
        if t.count("$") == 1 and t.endswith("$"):
            # Dangling closing dollar at the end of string, e.g. "Обоснование: правильный ответ -2\sin\frac{3x}{2}$"
            m_cyr = list(re.finditer(r"[а-яА-ЯёЁәіңғүұқөһӘІҢҒҮҰҚӨҺ][\s:,]*", t))
            if m_cyr:
                last_end = m_cyr[-1].end()
                t = t[:last_end].rstrip() + " $" + t[last_end:-1].strip() + "$"
            else:
                t = "$" + t
        else:
            last_d = t.rfind("$")
            tail = t[last_d + 1 :]
            diff = tail.count("{") - tail.count("}")
            if diff > 0:
                t += "}" * diff
            t += "$"

    # Wrap bare LaTeX expressions outside of math mode into $...$
    parts = re.split(r"(\$.*?\$)", t, flags=re.DOTALL)
    new_parts: list[str] = []

    bare_math_re = re.compile(
        r"([-+]?\s*\\(?:d?frac\{(?:[^{}]*|\{[^{}]*\})*\}\{(?:[^{}]*|\{[^{}]*\})*\}|"
        r"sqrt\{(?:[^{}]*|\{[^{}]*\})*\}|sqrt\[[^{}]*\]\{(?:[^{}]*|\{[^{}]*\})*\}|"
        r"operatorname\{(?:tg|ctg|arcsin|arccos|arctg|arcctg)\}\s*[a-zA-Z0-9\\_^{}]*|"
        r"(?:neq|le|ge|approx|times|cdot|pm|mp|leftrightarrow|rightarrow|leftarrow)\b|"
        r"(?:sin|cos|tg|ctg|arcsin|arccos|arctg|arcctg|alpha|beta|theta|pi|gamma|lambda)\b\s*[a-zA-Z0-9\\_^{}]*))"
    )

    for part in parts:
        if part.startswith("$") and part.endswith("$"):
            # Strip any accidental inner dollars
            inner = part[1:-1].replace("$", "").strip()
            new_parts.append(f"${inner}$")
        else:
            p = part
            # Convert literal \n or \\n into <br/> ONLY if not part of a LaTeX command like \neq
            p = re.sub(r"\\n(?![a-zA-Z])", "<br/>", p)
            p = p.replace("\n", "<br/>")
            # Wrap bare math without nesting
            p = bare_math_re.sub(lambda m: "$" + m.group(0).strip() + "$", p)
            new_parts.append(p)
    t = "".join(new_parts)

    # Clean empty math pairs $ $ and clean any inner dollars inside frac/sqrt
    t = re.sub(r"\$\s*\$", "", t)
    t = re.sub(
        r"(\\d?frac\{(?:[^{}]*|\{[^{}]*\})*\}\{(?:[^{}]*|\{[^{}]*\})*\})",
        lambda m: m.group(0).replace("$", ""),
        t,
    )
    t = re.sub(r"(\\sqrt\{(?:[^{}]*|\{[^{}]*\})*\})", lambda m: m.group(0).replace("$", ""), t)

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
    if "\\" in s and "$" not in s and not _CYRILLIC_RE.search(s):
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
    if "\\" in s and "$" not in s and not _CYRILLIC_RE.search(s):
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
            fig_item = chapter_figures_bytes[c_num]
            cap = fig_item[0]
            bts = fig_item[1] if len(fig_item) > 1 else None
            layout_type = fig_item[2] if len(fig_item) > 2 else "wide"
            anchor_subtopic = fig_item[3] if len(fig_item) > 3 else ""
            svg_text = fig_item[4] if len(fig_item) > 4 else None
            source_label = fig_item[5] if len(fig_item) > 5 else None

            clean_cap = re.sub(
                r"^(?:рис(?:унок)?|сурет)\s*\d*\s*[:.]\s*", "", cap, flags=re.IGNORECASE
            ).strip()
            if bts:
                chap["figure_b64"] = base64.b64encode(bts).decode("ascii")
            if svg_text:
                chap["figure_svg"] = svg_text
            chap["figure_source"] = source_label
            chap["figure_caption"] = clean_cap
            chap["figure_label"] = (
                f"Рис. {fig_counter}" if clean_lang == "ru" else f"Сурет {fig_counter}"
            )
            chap["figure_layout_type"] = layout_type
            chap["figure_anchor_subtopic"] = anchor_subtopic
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

    def _render_html(page_nums: dict[str, Any] | None = None) -> str:
        p_nums = page_nums or {}
        # Update chapter page numbers if detected
        for ch in chapters:
            c_num = ch.get("chapter_num")
            if c_num in p_nums:
                ch["page_num"] = p_nums[c_num]

        return template.render(
            title=doc_title,
            subtitle=handbook_data.get("subtitle", ""),
            subject=doc_subject,
            grade=handbook_data.get("grade", 10),
            language=clean_lang,
            academic_standard=doc_standard,
            cover_image_b64=cover_b64,
            study_tips=handbook_data.get("study_tips", []),
            how_to_use_items=handbook_data.get("how_to_use_items", []),
            design_theme=handbook_data.get("design_theme", {}),
            section_modules=handbook_data.get("section_modules", {}),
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
            structures_sheet=handbook_data.get("structures_sheet", []),
            synthesis_matrix=handbook_data.get("synthesis_matrix"),
            glossary=handbook_data.get("glossary", []),
            subject_profile=handbook_data.get("subject_profile", "quantitative"),
            exam_page_num=p_nums.get("exam_page_num"),
            answers_page_num=p_nums.get("answers_page_num"),
            formulas_page_num=p_nums.get("formulas_page_num"),
            glossary_page_num=p_nums.get("glossary_page_num"),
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

        async def _render_to_pdf(html_text: str) -> tuple[bytes, list[str]]:
            await page.set_content(html_text)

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

            # Check for KaTeX errors in DOM
            katex_errs = await page.evaluate("""() => {
                return Array.from(document.querySelectorAll('.katex-error')).map(e => e.textContent);
            }""")

            # Playwright DOM QA: inspect visible innerText for leaked unrendered LaTeX
            dom_leaks = await page.evaluate("""() => {
                const clone = document.body.cloneNode(true);
                const toRemove = clone.querySelectorAll('.katex-mathml, annotation, script, style, .katex-html');
                toRemove.forEach(el => el.remove());
                const visible = clone.innerText || '';
                const patterns = [/\\\\frac\\b/, /\\\\text\\b/, /\\\\operatorname\\b/, /\\\\sin\\b/, /\\\\cos\\b/, /\\\\left\\b/, /\\\\alpha\\b/, /\\\\times\\b/, /\\\\pm\\b/, /0\\{,\\}5/];
                const leaks = [];
                for (const p of patterns) {
                    const m = visible.match(p);
                    if (m) leaks.push(m[0]);
                }
                return leaks;
            }""")
            if dom_leaks:
                _logger.warning(
                    "[KaTeX DOM QA] Detected %d visible unrendered LaTeX leaks: %s",
                    len(dom_leaks),
                    dom_leaks,
                )

            pdf_out = await page.pdf(
                format="A4",
                print_background=True,
                display_header_footer=True,
                header_template=header_html,
                footer_template=footer_html,
                margin={"top": "18mm", "bottom": "16mm", "left": "16mm", "right": "16mm"},
            )
            return pdf_out, katex_errs

        # Pass 1: Render initial layout to discover actual page numbers
        initial_html = _render_html()
        pass1_pdf, _ = await _render_to_pdf(initial_html)

        # Detect page numbers via PyMuPDF (prioritizing unique anchor tokens)
        detected_pages: dict[str, Any] = {}
        try:
            import pymupdf

            doc1 = pymupdf.open(stream=pass1_pdf, filetype="pdf")
            for pno in range(len(doc1)):
                text = doc1[pno].get_text()
                actual_page = pno + 1

                # 1. High-precision Anchor Token Detection
                for ch in chapters:
                    c_num = ch.get("chapter_num")
                    if c_num not in detected_pages and (
                        f"@@TOC:chap_{c_num}@@" in text or f"[[TOC_ANCHOR_CHAP_{c_num}]]" in text
                    ):
                        detected_pages[c_num] = actual_page
                if "exam_page_num" not in detected_pages and (
                    "@@TOC:exam@@" in text or "[[TOC_ANCHOR_EXAM]]" in text
                ):
                    detected_pages["exam_page_num"] = actual_page
                if "answers_page_num" not in detected_pages and (
                    "@@TOC:answers@@" in text or "[[TOC_ANCHOR_ANSWERS]]" in text
                ):
                    detected_pages["answers_page_num"] = actual_page
                if "formulas_page_num" not in detected_pages and (
                    "@@TOC:formulas@@" in text or "[[TOC_ANCHOR_FORMULAS]]" in text
                ):
                    detected_pages["formulas_page_num"] = actual_page
                if "glossary_page_num" not in detected_pages and (
                    "@@TOC:glossary@@" in text or "[[TOC_ANCHOR_GLOSSARY]]" in text
                ):
                    detected_pages["glossary_page_num"] = actual_page

                # 2. Fallback heuristic detection (avoiding TOC page itself)
                is_toc_page = "Мазмұны" in text or "Оглавление" in text
                if not is_toc_page and actual_page >= 3:
                    for ch in chapters:
                        c_num = ch.get("chapter_num")
                        c_title = ch.get("title", "")
                        if c_num not in detected_pages:
                            if (f"{c_num}. " in text and c_title[:12].lower() in text.lower()) or (
                                f"Глава {c_num}" in text or f"{c_num}-тарау" in text
                            ):
                                detected_pages[c_num] = actual_page
                    if "exam_page_num" not in detected_pages and (
                        "Тренировочный вариант СОЧ" in text or "ТЖБ бақылау нұсқасы" in text
                    ):
                        detected_pages["exam_page_num"] = actual_page
                    if "answers_page_num" not in detected_pages and (
                        "Ответы и схема выставления баллов" in text
                        or "Жауаптар мен бағалау сызбасы" in text
                    ):
                        detected_pages["answers_page_num"] = actual_page
                    if "formulas_page_num" not in detected_pages and (
                        "Шпаргалка формул" in text
                        or "Формулалар жинағы" in text
                        or "Негізгі құрылымдар" in text
                        or "Сводка ключевых структур" in text
                    ):
                        detected_pages["formulas_page_num"] = actual_page
                    if "glossary_page_num" not in detected_pages and (
                        "Трёхъязычный академический словарь" in text
                        or "Үштілді академический сөздік" in text
                    ):
                        detected_pages["glossary_page_num"] = actual_page
            doc1.close()

            # Monotonic validation and interpolation
            curr_p = 3
            for ch in sorted(chapters, key=lambda x: x.get("chapter_num", 1)):
                c_num = ch.get("chapter_num", 1)
                if c_num in detected_pages:
                    if detected_pages[c_num] < curr_p:
                        detected_pages[c_num] = curr_p
                    else:
                        curr_p = detected_pages[c_num]
                else:
                    detected_pages[c_num] = curr_p
        except Exception as e:
            _logger.warning("[Two-Pass TOC] Page number detection warning: %s", e)

        # Pass 2: Re-render with exact page numbers injected
        final_html = _render_html(detected_pages)
        pdf_bytes, final_katex_errs = await _render_to_pdf(final_html)
        if final_katex_errs:
            _logger.warning(
                "[KaTeX] Detected %d KaTeX errors in final PDF: %s",
                len(final_katex_errs),
                final_katex_errs[:5],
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
