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


def normalize_latex_for_katex(text: str) -> str:
    """Normalizes raw LaTeX delimiters and unescaped brackets into standard KaTeX $ and $$.

    Replaces \\( ... \\) with $ ... $
    Replaces \\[ ... \\] with $$ ... $$
    Ensures single backslashes in math mode are preserved.
    """
    if not text:
        return ""
    t = str(text)

    # Convert \[ ... \] to $$ ... $$
    t = re.sub(r"\\\[(.*?)\\\]", r"$$\1$$", t, flags=re.DOTALL)

    # Convert \( ... \) to $ ... $
    t = re.sub(r"\\\((.*?)\\\)", r"$\1$", t, flags=re.DOTALL)

    return t


def build_jinja_env() -> Environment:
    """Builds configured Jinja2 environment with custom academic filters."""
    env = Environment(
        loader=FileSystemLoader(_TEMPLATES_DIR),
        autoescape=False,
    )
    env.filters["format_points"] = format_points
    env.filters["normalize_latex"] = normalize_latex_for_katex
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

    # Native running header and footer templates
    header_html = f"""<div style="font-size: 8pt; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; color: #64748b; width: 100%; display: flex; justify-content: space-between; padding: 0 16mm; border-bottom: 1px solid #e2e8f0; padding-bottom: 4px;">
        <span style="font-weight: 600; color: #334155;">{doc_subject} · {doc_title}</span>
        <span>{doc_standard[:50]}</span>
    </div>"""

    footer_html = """<div style="font-size: 8pt; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; color: #94a3b8; width: 100%; display: flex; justify-content: space-between; padding: 0 16mm; border-top: 1px solid #e2e8f0; padding-top: 4px;">
        <span>Knowly AI Education · NIS/BIL Standard</span>
        <span>Стр. <span class="pageNumber"></span> из <span class="totalPages"></span></span>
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
            margin={"top": "18mm", "bottom": "18mm", "left": "16mm", "right": "16mm"},
        )

        await browser.close()
        return pdf_bytes
