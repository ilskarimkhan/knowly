"""app/html_pdf_renderer.py - Publishing-Grade HTML + Jinja2 + KaTeX + Playwright PDF Engine.

Generates pixel-perfect academic study handbooks with embedded KaTeX WOFF2 fonts,
structured editorial prose/list rendering, dynamic running headers/footers, and exact two-pass TOC.
"""

from __future__ import annotations

import base64
import logging
import os
import re
from typing import Any

from jinja2 import Environment, FileSystemLoader

from app.handbook_i18n import get_i18n_strings
from app.latex_sanitizer import (
    clean_definition_text,
    clean_example_title,
    clean_internal_ids,
    clean_step_action,
    heal_json_control_char_latex,
    normalize_physical_units,
    repair_truncated_fractions,
    strip_decorative_emojis,
    wrap_cyrillic_in_math_segment,
)

_logger = logging.getLogger(__name__)
_TEMPLATES_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "templates"))
_KATEX_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "static", "katex"))
_CACHED_KATEX_CSS: str | None = None


def _get_inlined_katex_css() -> str:
    """Loads katex.min.css and embeds local WOFF2 fonts as base64 data URIs.

    Because Playwright's page.set_content() runs on about:blank, relative url(fonts/...)
    would otherwise fail to load, causing tofu boxes on symbols like \\neq or \\mathbb{R}.
    """
    global _CACHED_KATEX_CSS
    if _CACHED_KATEX_CSS is not None:
        return _CACHED_KATEX_CSS

    css_path = os.path.join(_KATEX_DIR, "katex.min.css")
    if not os.path.exists(css_path):
        _CACHED_KATEX_CSS = ""
        return ""

    with open(css_path, encoding="utf-8") as f:
        css = f.read()

    fonts_dir = os.path.join(_KATEX_DIR, "fonts")

    def _replace_src(match: re.Match) -> str:
        woff2_rel = match.group(1)
        woff2_file = os.path.join(fonts_dir, os.path.basename(woff2_rel))
        if os.path.exists(woff2_file):
            with open(woff2_file, "rb") as bf:
                b64 = base64.b64encode(bf.read()).decode("ascii")
            return f'src:url("data:font/woff2;base64,{b64}") format("woff2")'
        return match.group(0)

    # Replace src:url(fonts/Foo.woff2) format("woff2"),url(fonts/Foo.woff) format("woff"),url(fonts/Foo.ttf) format("truetype")
    css = re.sub(
        r'src:url\((fonts/[^)]+\.woff2)\)\s*format\("woff2"\)(?:,url\([^)]+\)\s*format\("[^"]+"\))*',
        _replace_src,
        css,
    )
    _CACHED_KATEX_CSS = css
    return css


def format_points(n: int, lang: str = "ru") -> str:
    """Grammatically correct formatting of points/marks in Russian and Kazakh."""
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
    """Normalizes raw LaTeX delimiters, heals JSON control chars, fixes brackets, and wraps bare formulas."""
    if not text:
        return ""
    t = str(text).strip()
    if not t:
        return ""

    # Heal JSON control-char collisions (\neq, \frac, \times, \beta, \right) and clean artifacts
    t = heal_json_control_char_latex(t)
    t = strip_decorative_emojis(t)
    t = clean_internal_ids(t)
    t = normalize_physical_units(t)

    # Clean raw LaTeX references, CJK leaks, stray line-slashes, and convert markdown bold
    t = re.sub(r"\\ref\{[^{}]*\}", "иллюстрации раздела", t)
    t = t.replace("полупр差ом", "полуразностью").replace("差", "разностью")
    t = re.sub(r"[\u4e00-\u9fff]", "", t)
    t = re.sub(r"(?:^|\n)\s*\\{1,2}\s*(?=\n|$)", "\n", t)
    t = re.sub(r"(?<!\\)\boperatorname\{", r"\\operatorname{", t)
    t = re.sub(r"\*\*(.*?)\*\*", r"<strong>\1</strong>", t)

    # Convert \[ ... \] to $$ ... $$ and \( ... \) to $ ... $
    t = re.sub(r"\\\[(.*?)\\\]", r"$$\1$$", t, flags=re.DOTALL)
    t = re.sub(r"\\\((.*?)\\\)", r"$\1$", t, flags=re.DOTALL)
    t = re.sub(r"\\+$", "", t).strip()

    # Protect display math $$...$$
    display_blocks: list[str] = []

    def _save_display(m: re.Match) -> str:
        content = m.group(0)[2:-2].strip().replace("$", "")
        content = wrap_cyrillic_in_math_segment(repair_truncated_fractions(content))
        diff = content.count("{") - content.count("}")
        if diff > 0:
            content += "}" * diff
        display_blocks.append(f"$${content}$$")
        return f"__DISPLAY_MATH_{len(display_blocks) - 1}__"

    t = re.sub(r"\$\$.*?\$\$", _save_display, t, flags=re.DOTALL)

    # Preemptively repair common broken fraction syntax from LLM output
    t = re.sub(r"\\frac\{(\d+)\}\\*([a-zA-Z]+)\}", r"\\frac{\1\\\2}", t)
    t = re.sub(r"\\frac\{\}\s*\\*([a-zA-Z0-9]+)\}", r"\\frac{\\\1}", t)
    t = repair_truncated_fractions(t)

    # Fix unclosed curly braces inside existing inline math $...$ and wrap Cyrillic subscripts
    def _fix_inline_braces(m: re.Match) -> str:
        content = m.group(1).replace("$", "")
        content = wrap_cyrillic_in_math_segment(repair_truncated_fractions(content))
        diff = content.count("{") - content.count("}")
        if diff > 0:
            content += "}" * diff
        return f"${content}$"

    t = re.sub(r"(?<!\$)\$(?!\$)(.*?)(?<!\$)\$(?!\$)", _fix_inline_braces, t, flags=re.DOTALL)

    # Fix bare Cyrillic subscript outside math: P_реальная -> $P_{\text{реальная}}$
    if "$" not in t:
        t = re.sub(
            r"\b([A-Za-z])_([а-яёА-ЯЁӘІҢҒҮҰҚӨҺәіңғүұқөһ]{2,})\b",
            r"$\1_{\\text{\2}}$",
            t,
        )

    # Pure standalone formula without Cyrillic letters
    if not _CYRILLIC_RE.search(t) and "\\" in t and "$" not in t:
        t = f"${t}$"

    # Repair unbalanced $
    unescaped_dollars = len(re.findall(r"(?<!\\)\$", t))
    if unescaped_dollars % 2 != 0:
        if t.count("$") == 1 and t.endswith("$"):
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
        r"operatorname\{(?:tg|ctg|arcsin|arccos|arctg|arcctg|tan|cot)\}\s*[a-zA-Z0-9\\_^{}]*|"
        r"(?:neq|le|ge|approx|times|cdot|pm|mp|leftrightarrow|rightarrow|leftarrow|infty|in|setminus)\b|"
        r"(?:sin|cos|tg|ctg|arcsin|arccos|arctg|arcctg|alpha|beta|theta|pi|gamma|lambda)\b\s*[a-zA-Z0-9\\_^{}]*))"
    )

    for part in parts:
        if part.startswith("$") and part.endswith("$"):
            inner = part[1:-1].replace("$", "").strip()
            new_parts.append(f"${inner}$")
        else:
            p = part
            p = re.sub(r"\\n(?![a-zA-Z])", "<br/>", p)
            p = p.replace("\n", "<br/>")
            p = bare_math_re.sub(lambda m: "$" + m.group(0).strip() + "$", p)
            new_parts.append(p)
    t = "".join(new_parts)

    # Clean empty math pairs $ $ and inner dollars inside frac/sqrt
    t = re.sub(r"\$\s*\$", "", t)
    t = re.sub(
        r"(\\d?frac\{(?:[^{}]*|\{[^{}]*\})*\}\{(?:[^{}]*|\{[^{}]*\})*\})",
        lambda m: m.group(0).replace("$", ""),
        t,
    )
    t = re.sub(r"(\\sqrt\{(?:[^{}]*|\{[^{}]*\})*\})", lambda m: m.group(0).replace("$", ""), t)

    # Collapse stray multiple <br/>
    t = re.sub(r"(?:<br/>\s*){3,}", "<br/><br/>", t)

    # Restore display blocks
    for idx, block in enumerate(display_blocks):
        t = t.replace(f"__DISPLAY_MATH_{idx}__", block)

    return t


def _auto_bold_list_lead(item_html: str) -> str:
    """Bolds a short lead-in label before a colon in a bullet item if not already bolded."""
    s = item_html.strip()
    if s.startswith("<strong>") or ":" not in s:
        return s
    colon_idx = s.find(":")
    lead = s[:colon_idx].strip()
    rest = s[colon_idx + 1 :].strip()
    # Only bold if lead is 1-5 words, no math $, no HTML tags
    if 2 <= len(lead) <= 55 and len(lead.split()) <= 5 and "$" not in lead and "<" not in lead:
        return f"<strong>{lead}:</strong> {rest}"
    return s


def render_prose_html(text: Any) -> str:
    """Converts multi-sentence academic prose (including inline/multiline Markdown lists) into clean HTML."""
    if not text:
        return ""
    raw = str(text).strip()
    if not raw:
        return ""

    # First normalize inline '* Item:' patterns that LLM jammed onto a single line
    # e.g. "Это включает: * Изменение ландшафта: ... * Загрязнение атмосферы: ..."
    # Protect math segments before splitting inline asterisks!
    math_stash: list[str] = []

    def _stash_math(m: re.Match) -> str:
        math_stash.append(m.group(0))
        return f"__PROSE_MATH_{len(math_stash) - 1}__"

    staged = re.sub(r"\$\$.*?\$\$|\$(?!\$).*?\$(?!\$)", _stash_math, raw, flags=re.DOTALL)

    # Break inline markdown bullets (`: * Ааа` or `. * Ааа`) onto new lines
    staged = re.sub(
        r"(?<=[:.;])\s+\*\s+(?=[А-ЯЁӘІҢҒҮҰҚӨҺA-Z\*])",
        "\n* ",
        staged,
    )
    # Also break inline sub-bullets (` * Эрозии почв:`)
    staged = re.sub(
        r"\s+\*\s+([А-ЯЁӘІҢҒҮҰҚӨҺA-Z][а-яёәіңғүұқөһa-zA-Z\s\(\)\-]{2,45}:)",
        r"\n* \1",
        staged,
    )

    for idx, m_block in enumerate(math_stash):
        staged = staged.replace(f"__PROSE_MATH_{idx}__", m_block)

    lines = [ln.strip() for ln in staged.splitlines() if ln.strip()]
    if not lines:
        return ""

    blocks: list[str] = []
    para_buf: list[str] = []
    list_buf: list[str] = []

    def _flush_para() -> None:
        if para_buf:
            joined = " ".join(para_buf)
            norm = normalize_latex_for_katex(joined)
            if norm:
                blocks.append(f'<p class="editorial-p">{norm}</p>')
            para_buf.clear()

    def _flush_list() -> None:
        if list_buf:
            li_tags = []
            for item in list_buf:
                norm_item = _auto_bold_list_lead(normalize_latex_for_katex(item))
                if norm_item:
                    li_tags.append(f"<li>{norm_item}</li>")
            if li_tags:
                blocks.append(f'<ul class="editorial-list">{"".join(li_tags)}</ul>')
            list_buf.clear()

    bullet_re = re.compile(r"^(?:[\*\•\-–]\s+)(.+)$")

    for ln in lines:
        # Ignore standalone LaTeX backslash artifacts
        if ln in ("\\", "\\\\"):
            continue
        m_bul = bullet_re.match(ln)
        if m_bul:
            _flush_para()
            list_buf.append(m_bul.group(1).strip())
        else:
            _flush_list()
            para_buf.append(ln)

    _flush_para()
    _flush_list()

    return "\n".join(blocks)


def format_math_block(val: Any) -> str:
    """Formats a display math block, ensuring one clean $$...$$ wrapper without nested dollars or broken braces."""
    if not val:
        return ""
    s = heal_json_control_char_latex(str(val)).strip()
    if not s:
        return ""
    if s.startswith("$$") and s.endswith("$$") and len(s) >= 4:
        s = s[2:-2].strip()
    elif s.startswith("$") and s.endswith("$") and len(s) >= 2:
        s = s[1:-1].strip()
    elif s.startswith(r"\[") and s.endswith(r"\]") and len(s) >= 4:
        s = s[2:-2].strip()
    elif s.startswith(r"\(") and s.endswith(r"\)") and len(s) >= 4:
        s = s[2:-2].strip()
    s = re.sub(r"\\+$", "", s).strip()
    s = s.replace("$", "")
    s = re.sub(r"(?<!\\)\boperatorname\{", r"\\operatorname{", s)
    s = wrap_cyrillic_in_math_segment(repair_truncated_fractions(s))
    diff = s.count("{") - s.count("}")
    if diff > 0:
        s += "}" * diff
    return f"$${s}$$"


def format_table_cell(cell: Any) -> str:
    """Formats a table cell, auto-wrapping LaTeX expressions in math delimiters."""
    if not cell:
        return ""
    s = heal_json_control_char_latex(str(cell)).strip()
    if not s:
        return ""
    if "\\" in s and "$" not in s and not _CYRILLIC_RE.search(s):
        s = repair_truncated_fractions(s)
        diff = s.count("{") - s.count("}")
        if diff > 0:
            s += "}" * diff
        return f"${s}$"
    return normalize_latex_for_katex(s)


def format_key_answer(ans: Any) -> str:
    """Formats self-check and exam answers, ensuring formulas are enclosed in KaTeX math mode."""
    if not ans:
        return ""
    s = heal_json_control_char_latex(str(ans)).strip()
    if not s:
        return ""
    if "\\" in s and "$" not in s and not _CYRILLIC_RE.search(s):
        s = repair_truncated_fractions(s)
        diff = s.count("{") - s.count("}")
        if diff > 0:
            s += "}" * diff
        return f"${s}$"
    return normalize_latex_for_katex(s)


def format_clean_def(definition: Any, term: str = "") -> str:
    """Cleans tautological term prefix from definition and renders LaTeX."""
    cleaned = clean_definition_text(term, str(definition or ""))
    return normalize_latex_for_katex(cleaned)


def format_clean_ex_title(title: Any) -> str:
    """Strips redundant 'Пример 1.1:' prefix from worked example title and renders LaTeX."""
    cleaned = clean_example_title(str(title or ""))
    return normalize_latex_for_katex(cleaned)


def format_clean_step(action: Any) -> str:
    """Strips redundant 'Шаг 1:' / '1.' prefix from solution step description and renders LaTeX."""
    cleaned = clean_step_action(str(action or ""))
    return normalize_latex_for_katex(cleaned)


def build_jinja_env() -> Environment:
    """Builds configured Jinja2 environment with custom academic filters."""
    env = Environment(
        loader=FileSystemLoader(_TEMPLATES_DIR),
        autoescape=False,
    )
    env.filters["format_points"] = format_points
    env.filters["normalize_latex"] = normalize_latex_for_katex
    env.filters["render_prose"] = render_prose_html
    env.filters["format_math_block"] = format_math_block
    env.filters["format_table_cell"] = format_table_cell
    env.filters["format_key_answer"] = format_key_answer
    env.filters["clean_def"] = format_clean_def
    env.filters["clean_ex_title"] = format_clean_ex_title
    env.filters["clean_step"] = format_clean_step
    return env


async def render_handbook_pdf_playwright(
    handbook_data: dict[str, Any],
    cover_image_bytes: bytes | None = None,
    chapter_figures_bytes: dict[int, tuple[Any, ...]] | None = None,
    language: str = "ru",
) -> bytes:
    """Renders complete handbook using HTML, Jinja2, embedded KaTeX WOFF2 fonts, and Playwright."""
    from playwright.async_api import async_playwright

    clean_lang = (language or "ru").lower().strip()
    i18n = get_i18n_strings(clean_lang)

    cover_b64 = base64.b64encode(cover_image_bytes).decode("ascii") if cover_image_bytes else None

    # Enrich chapters with figures and numbering
    chapters = handbook_data.get("chapters", [])
    fig_counter = 1
    for chap in chapters:
        c_num = chap.get("chapter_num", 1)
        if chapter_figures_bytes and c_num in chapter_figures_bytes:
            fig_item = chapter_figures_bytes[c_num]
            cap = fig_item[0] or ""
            bts = fig_item[1] if len(fig_item) > 1 else None
            layout_type = fig_item[2] if len(fig_item) > 2 else "wide"
            anchor_subtopic = fig_item[3] if len(fig_item) > 3 else ""
            svg_text = fig_item[4] if len(fig_item) > 4 else None
            source_label = fig_item[5] if len(fig_item) > 5 else None

            clean_cap = re.sub(
                r"^(?:рис(?:унок|\.)?|сурет)\s*\d*(?:\.\d+)?\s*[:.\-–]?\s*",
                "",
                str(cap),
                flags=re.IGNORECASE,
            ).strip()
            if bts:
                chap["figure_b64"] = base64.b64encode(bts).decode("ascii")
            if svg_text:
                chap["figure_svg"] = svg_text
                chap["is_html_infographic"] = "html-infographic-card" in svg_text
            chap["figure_source"] = source_label
            chap["figure_caption"] = clean_cap
            chap["figure_label"] = (
                f"Рис. {fig_counter}" if clean_lang == "ru" else f"Сурет {fig_counter}"
            )
            chap["figure_layout_type"] = (
                "wide" if chap.get("is_html_infographic") else layout_type
            )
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

    def _render_html(
        page_nums: dict[str, Any] | None = None,
        include_toc_tokens: bool = True,
    ) -> str:
        p_nums = page_nums or {}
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
                else f"«{doc_title}» бойынша ТЖБ бақылау нұсқасы",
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
            include_toc_tokens=include_toc_tokens,
            i18n=i18n,
        )

    prep_label = "ТЖБ-ға дайындық" if clean_lang == "kz" else "Подготовка к СОЧ"
    grade_val = handbook_data.get("grade", 10)
    course_name = f"{doc_subject} · {grade_val} {'сынып' if clean_lang == 'kz' else 'класс'} · {prep_label}"
    short_header_title = doc_title if len(doc_title) <= 68 else (doc_title[:65].rstrip() + "…")

    header_html = f"""<div style="font-size: 7.5pt; font-family: 'Inter', 'PT Sans', 'Segoe UI', Arial, sans-serif; color: #64748B; width: 100%; display: flex; justify-content: space-between; align-items: center; padding: 0 16mm 3px 16mm; border-bottom: 0.5pt solid #E2E8F0; letter-spacing: 0.01em;">
        <span style="font-weight: 700; color: #334155; text-transform: uppercase; font-size: 7pt; letter-spacing: 0.05em;">{course_name}</span>
        <span style="color: #64748B; font-style: italic;">{short_header_title}</span>
    </div>"""

    footer_html = """<div style="font-size: 8pt; font-family: 'Inter', 'PT Sans', 'Segoe UI', Arial, sans-serif; color: #64748B; width: 100%; display: flex; justify-content: center; align-items: center; padding-top: 2px;">
        <span style="font-weight: 600; color: #475569;" class="pageNumber"></span>
    </div>"""

    inlined_katex_css = _get_inlined_katex_css()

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

            js_path = os.path.join(_KATEX_DIR, "katex.min.js")
            auto_js_path = os.path.join(_KATEX_DIR, "contrib", "auto-render.min.js")
            mhchem_js_path = os.path.join(_KATEX_DIR, "contrib", "mhchem.min.js")

            if inlined_katex_css:
                await page.add_style_tag(content=inlined_katex_css)
            if os.path.exists(js_path):
                await page.add_script_tag(path=js_path)
            if os.path.exists(mhchem_js_path):
                await page.add_script_tag(path=mhchem_js_path)
            if os.path.exists(auto_js_path):
                await page.add_script_tag(path=auto_js_path)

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

            await page.evaluate("() => document.fonts.ready")

            katex_errs = await page.evaluate("""() => {
                return Array.from(document.querySelectorAll('.katex-error')).map(e => e.textContent);
            }""")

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
                margin={"top": "17mm", "bottom": "15mm", "left": "16mm", "right": "16mm"},
            )
            return pdf_out, katex_errs

        # Pass 1: Render with invisible inline TOC anchor tokens inside headings
        initial_html = _render_html(include_toc_tokens=True)
        pass1_pdf, _ = await _render_to_pdf(initial_html)

        detected_pages: dict[str, Any] = {}
        try:
            import pymupdf

            doc1 = pymupdf.open(stream=pass1_pdf, filetype="pdf")
            for pno in range(len(doc1)):
                text = doc1[pno].get_text()
                actual_page = pno + 1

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

                # Fallback heuristic detection (avoiding TOC pages 1-2)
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
                        "Ключи и схема оценивания" in text
                        or "Жауаптар мен бағалау сызбасы" in text
                    ):
                        detected_pages["answers_page_num"] = actual_page
                    if "formulas_page_num" not in detected_pages and (
                        "Сводный справочник формул" in text
                        or "Экспресс-синтез ключевых закономерностей" in text
                        or "Сводка ключевых структур" in text
                        or "Формулалар жинағы" in text
                        or "Негізгі заңдылықтардың экспресс-синтезі" in text
                    ):
                        detected_pages["formulas_page_num"] = actual_page
                    if "glossary_page_num" not in detected_pages and (
                        "Трёхъязычный академический словарь" in text
                        or "Үштілді академиялық сөздік" in text
                    ):
                        detected_pages["glossary_page_num"] = actual_page
            doc1.close()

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

        # Pass 2: Re-render WITHOUT TOC anchor tokens so PDF text/OCR layer is 100% clean!
        final_html = _render_html(detected_pages, include_toc_tokens=False)
        pdf_bytes, final_katex_errs = await _render_to_pdf(final_html)
        if final_katex_errs:
            _logger.warning(
                "[KaTeX] Detected %d KaTeX errors in final PDF: %s",
                len(final_katex_errs),
                final_katex_errs[:5],
            )

        await browser.close()

    # Redact running header and page number from cover page (Page 1)
    try:
        import pymupdf

        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        if len(doc) > 0:
            p1 = doc[0]
            w, h = p1.rect.width, p1.rect.height
            top_rect = pymupdf.Rect(0, 0, w, 17 * 72 / 25.4)
            bottom_rect = pymupdf.Rect(0, h - 15 * 72 / 25.4, w, h)
            p1.add_redact_annot(top_rect)
            p1.add_redact_annot(bottom_rect)
            p1.apply_redactions()
            pdf_bytes = doc.tobytes(deflate=True)
        doc.close()
    except Exception as e:
        _logger.warning("Cover header redaction skipped: %s", e)

    return pdf_bytes
