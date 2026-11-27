r"""app/html_pdf_renderer.py — Publishing-Grade HTML + Jinja2 + KaTeX + Playwright PDF Engine.

Supports both the universal 17-Block Agent (`is_block_mode=True`) and legacy
`theory_sections` schemas, featuring:
- Inlined Base64 WOFF2 KaTeX fonts (zero tofu on `about:blank`);
- `document.fonts.ready` synchronization;
- Strict Playwright visible-DOM audit (clones `document.body`, strips `.katex-mathml`
  and `annotation`, auto-heals any `.katex-error` or raw `\frac`, `\operatorname`,
  `\sin\left`, `\text`, `fig_`, `**`, `{,}` before PDF export);
- Two-Pass TOC via hidden `@@TOC:<id>@@` markers with monotonic page numbers.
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
    """Loads katex.min.css and embeds local WOFF2 fonts as base64 data URIs."""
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

    css = re.sub(
        r'src:url\((fonts/[^)]+\.woff2)\)\s*format\("woff2"\)(?:,url\([^)]+\)\s*format\("[^"]+"\))*',
        _replace_src,
        css,
    )
    _CACHED_KATEX_CSS = css
    return css


def format_points(n: int, lang: str = "ru") -> str:
    """Grammatically correct formatting of points/marks in Russian, Kazakh, and English."""
    clean_lang = (lang or "ru").lower().strip()
    if clean_lang == "kz":
        return f"{n} балл"
    if clean_lang == "en":
        return f"{n} pt" if abs(int(n)) == 1 else f"{n} pts"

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

    t = heal_json_control_char_latex(t)
    t = strip_decorative_emojis(t)
    t = clean_internal_ids(t)
    t = re.sub(
        r"\(\s*(?:см\.?\s*)?(?:vis|fig)_[a-zA-Z0-9_]+\s*\)|\b(?:vis|fig)_\d+_\d+\b",
        "",
        t,
        flags=re.IGNORECASE,
    )
    t = normalize_physical_units(t)

    # Clean `{,}` decimal comma artifact outside/inside math
    t = t.replace("{,}", ",")

    t = re.sub(r"\\ref\{[^{}]*\}", "иллюстрации раздела", t)
    t = re.sub(r"[\u4e00-\u9fff]", "", t)
    t = re.sub(r"(?:^|\n)\s*\\{1,2}\s*(?=\n|$)", "\n", t)
    t = re.sub(r"(?<!\\)\boperatorname\{", r"\\operatorname{", t)
    t = re.sub(r"\*\*(.*?)\*\*", r"<strong>\1</strong>", t)
    t = t.replace("**", "")

    # Convert \[ ... \] to $$ ... $$ and \( ... \) to $ ... $
    t = re.sub(r"\\\[(.*?)\\\]", r"$$\1$$", t, flags=re.DOTALL)
    t = re.sub(r"\\\((.*?)\\\)", r"$\1$", t, flags=re.DOTALL)
    t = re.sub(r"\\+$", "", t).strip()

    display_blocks: list[str] = []

    def _save_display(m: re.Match) -> str:
        content = m.group(0)[2:-2].strip().replace("$", "")
        content = wrap_cyrillic_in_math_segment(repair_truncated_fractions(content))
        diff = content.count("{") - content.count("}")
        if diff > 0:
            content += "}" * diff
        elif diff < 0:
            content = "{" * (-diff) + content
        display_blocks.append(f"$${content}$$")
        return f"__DISPLAY_MATH_{len(display_blocks) - 1}__"

    t = re.sub(r"\$\$.*?\$\$", _save_display, t, flags=re.DOTALL)

    t = re.sub(r"\\frac\{(\d+)\}\\*([a-zA-Z]+)\}", r"\\frac{\1\\\2}", t)
    t = re.sub(r"\\frac\{\}\s*\\*([a-zA-Z0-9]+)\}", r"\\frac{\\\1}", t)
    t = repair_truncated_fractions(t)

    def _fix_inline_braces(m: re.Match) -> str:
        content = m.group(1).replace("$", "")
        content = wrap_cyrillic_in_math_segment(repair_truncated_fractions(content))
        diff = content.count("{") - content.count("}")
        if diff > 0:
            content += "}" * diff
        elif diff < 0:
            content = "{" * (-diff) + content
        return f"${content}$"

    t = re.sub(r"(?<!\$)\$(?!\$)(.*?)(?<!\$)\$(?!\$)", _fix_inline_braces, t, flags=re.DOTALL)

    if "$" not in t:
        t = re.sub(
            r"\b([A-Za-z])_([а-яёА-ЯЁӘІҢҒҮҰҚӨҺәіңғүұқөһ]{2,})\b",
            r"$\1_{\\text{\2}}$",
            t,
        )

    if not _CYRILLIC_RE.search(t) and "\\" in t and "$" not in t:
        t = f"${t}$"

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

    parts = re.split(r"(\$.*?\$)", t, flags=re.DOTALL)
    new_parts: list[str] = []

    bare_math_re = re.compile(
        r"([-+]?\s*\\(?:d?frac\{(?:[^{}]*|\{[^{}]*\})*\}\{(?:[^{}]*|\{[^{}]*\})*\}|"
        r"sqrt\{(?:[^{}]*|\{[^{}]*\})*\}|sqrt\[[^{}]*\]\{(?:[^{}]*|\{[^{}]*\})*\}|"
        r"operatorname\{(?:tg|ctg|arcsin|arccos|arctg|arcctg|tan|cot)\}\s*[a-zA-Z0-9\\_^{}()°]*|"
        r"text\{[^{}]*\}|mathbb\{[A-Z]\}|"
        r"(?:neq|le|ge|approx|times|cdot|pm|mp|leftrightarrow|rightarrow|leftarrow|infty|in|setminus|circ)\b|"
        r"(?:sin|cos|tg|ctg|tan|cot|arcsin|arccos|arctg|arcctg|alpha|beta|theta|pi|gamma|lambda)(?:\s*\\left\([^)]*\\right\)|(?:\s*|\b)[a-zA-Z0-9\\_^{}()°]*)))"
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

    t = re.sub(r"\$\s*\$", "", t)
    t = re.sub(
        r"(\\d?frac\{(?:[^{}]*|\{[^{}]*\})*\}\{(?:[^{}]*|\{[^{}]*\})*\})",
        lambda m: m.group(0).replace("$", ""),
        t,
    )
    t = re.sub(r"(\\sqrt\{(?:[^{}]*|\{[^{}]*\})*\})", lambda m: m.group(0).replace("$", ""), t)
    t = re.sub(r"(?:<br/>\s*){3,}", "<br/><br/>", t)

    for idx, block in enumerate(display_blocks):
        t = t.replace(f"__DISPLAY_MATH_{idx}__", block)

    return t


def _auto_bold_list_lead(item_html: str) -> str:
    s = item_html.strip()
    if s.startswith("<strong>") or ":" not in s:
        return s
    colon_idx = s.find(":")
    lead = s[:colon_idx].strip()
    rest = s[colon_idx + 1 :].strip()
    if 2 <= len(lead) <= 55 and len(lead.split()) <= 5 and "$" not in lead and "<" not in lead:
        return f"<strong>{lead}:</strong> {rest}"
    return s


def render_prose_html(text: Any) -> str:
    """Converts academic prose or paragraph strings into clean HTML."""
    if not text:
        return ""
    raw = str(text).strip()
    if not raw:
        return ""

    math_stash: list[str] = []

    def _stash_math(m: re.Match) -> str:
        math_stash.append(m.group(0))
        return f"__PROSE_MATH_{len(math_stash) - 1}__"

    staged = re.sub(r"\$\$.*?\$\$|\$(?!\$).*?\$(?!\$)", _stash_math, raw, flags=re.DOTALL)
    staged = re.sub(r"(?<=[:.;])\s+\*\s+(?=[А-ЯЁӘІҢҒҮҰҚӨҺA-Z\*])", "\n* ", staged)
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
    """Formats a display math block into a clean $$...$$ wrapper with balanced braces."""
    if not val:
        return ""
    s = heal_json_control_char_latex(str(val)).strip()
    if not s:
        return ""
    s = s.replace("{,}", ",")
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
    # Balance \left and \right so KaTeX never throws a delimiter mismatch error
    left_cnt = len(re.findall(r"\\left\b", s))
    right_cnt = len(re.findall(r"\\right\b", s))
    if left_cnt != right_cnt:
        s = re.sub(r"\\left\s*", "", s)
        s = re.sub(r"\\right\s*", "", s)
    diff = s.count("{") - s.count("}")
    if diff > 0:
        s += "}" * diff
    elif diff < 0:
        s = "{" * (-diff) + s
    return f"$${s}$$"


def format_table_cell(cell: Any) -> str:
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
    cleaned = clean_definition_text(term, str(definition or ""))
    return normalize_latex_for_katex(cleaned)


def format_clean_ex_title(title: Any) -> str:
    cleaned = clean_example_title(str(title or ""))
    return normalize_latex_for_katex(cleaned)


def format_clean_step(action: Any) -> str:
    cleaned = clean_step_action(str(action or ""))
    return normalize_latex_for_katex(cleaned)


def build_jinja_env() -> Environment:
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
    """Renders complete handbook via Jinja2 + embedded KaTeX WOFF2 + Playwright DOM Audit + Two-Pass TOC."""
    from playwright.async_api import async_playwright

    clean_lang = (language or handbook_data.get("language") or "ru").lower().strip()
    i18n = get_i18n_strings(clean_lang)
    is_block_mode = bool(handbook_data.get("is_block_mode"))

    cover_b64 = base64.b64encode(cover_image_bytes).decode("ascii") if cover_image_bytes else None
    cover_data_uri = handbook_data.get("cover_data_uri") or (
        f"data:image/png;base64,{cover_b64}" if cover_b64 else ""
    )

    chapters = handbook_data.get("chapters", [])
    visuals_by_id: dict[str, Any] = handbook_data.get("visuals_by_id") or {}

    # Number resolved block visuals sequentially (Рис. 1, Рис. 2...)
    fig_counter = 1
    if is_block_mode:
        for chap in chapters:
            for blk in chap.get("blocks") or []:
                if blk.get("type") == "visual_slot":
                    vid = blk.get("visual_id")
                    if vid and vid in visuals_by_id:
                        vobj = visuals_by_id[vid]
                        lbl_prefix = (
                            "Сурет"
                            if clean_lang == "kz"
                            else ("Fig." if clean_lang == "en" else "Рис.")
                        )
                        vobj["figure_label"] = f"{lbl_prefix} {fig_counter}"
                        fig_counter += 1
    else:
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

    # Self-check keys for appendix
    all_self_check_keys: list[dict[str, Any]] = []
    if is_block_mode and handbook_data.get("self_check_appendix"):
        for item in handbook_data["self_check_appendix"]:
            all_self_check_keys.append(
                {
                    "chapter_num": item.get("chapter_num", 1),
                    "id": item.get("q_id", ""),
                    "question": item.get("question", ""),
                    "answer": item.get("answer", ""),
                }
            )
    else:
        for chap in chapters:
            c_num = chap.get("chapter_num", 1)
            for sc in chap.get("self_check", []):
                all_self_check_keys.append(
                    {
                        "chapter_num": c_num,
                        "id": sc.get("id", ""),
                        "question": sc.get("question", ""),
                        "answer": sc.get("answer", ""),
                    }
                )

    env = build_jinja_env()
    template = env.get_template("handbook.html")

    doc_title = handbook_data.get("title", "Академический конспект")
    doc_subject = handbook_data.get("subject", "Академический курс")
    audience_level = handbook_data.get(
        "audience_level",
        f"{handbook_data.get('grade', 10)} {'сынып' if clean_lang == 'kz' else 'класс'}",
    )
    doc_standard = handbook_data.get(
        "curriculum_standard",
        "ҚР Оқу-ағарту министрлігінің мемлекеттік стандарты (НЗМ / БИЛ бейіні)"
        if clean_lang == "kz"
        else "Академический стандарт профильного обучения (НИШ / БИЛ / Cambridge)",
    )

    exam_obj = handbook_data.get("exam")
    has_exam = bool(
        exam_obj
        and (exam_obj.get("section_a") or exam_obj.get("section_b"))
        and handbook_data.get("include_exam", True)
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
            is_block_mode=is_block_mode,
            title=doc_title,
            book_title=handbook_data.get("book_title") or doc_title,
            subtitle=handbook_data.get("subtitle", ""),
            subject=doc_subject,
            audience_level=audience_level,
            grade=handbook_data.get("grade", 10),
            language=clean_lang,
            document_mode=handbook_data.get("document_mode", "exam_prep"),
            include_exam=has_exam,
            academic_standard=doc_standard,
            cover_image_b64=cover_b64,
            cover_data_uri=cover_data_uri,
            effective_cover_style=handbook_data.get("effective_cover_style", "typographic_clean"),
            study_tips=handbook_data.get("study_tips", []),
            how_to_use_items=handbook_data.get("how_to_use_items", []),
            design_theme=handbook_data.get("design_theme", {}),
            section_modules=handbook_data.get("section_modules", {}),
            spec_map=handbook_data.get("spec_map", []),
            chapters=chapters,
            visuals_by_id=visuals_by_id,
            exam=exam_obj if has_exam else None,
            exam_title=handbook_data.get(
                "exam_title",
                f"Тренировочный вариант СОЧ по теме «{doc_title}»"
                if clean_lang != "kz"
                else f"«{doc_title}» бойынша ТЖБ бақылау нұсқасы",
            ),
            all_self_check_keys=all_self_check_keys,
            formula_sheet=handbook_data.get("formula_sheet", []),
            structures_sheet=handbook_data.get("structures_sheet", []),
            synthesis_matrix=handbook_data.get("synthesis_matrix"),
            synthesis_sheet=handbook_data.get("synthesis_sheet"),
            glossary=handbook_data.get("glossary", []),
            subject_profile=handbook_data.get("subject_profile", "quantitative"),
            exam_page_num=p_nums.get("exam_page_num"),
            answers_page_num=p_nums.get("answers_page_num"),
            formulas_page_num=p_nums.get("formulas_page_num"),
            glossary_page_num=p_nums.get("glossary_page_num"),
            include_toc_tokens=include_toc_tokens,
            i18n=i18n,
        )

    course_name = f"{doc_subject} · {audience_level}"
    short_header_title = doc_title if len(doc_title) <= 68 else (doc_title[:65].rstrip() + "…")

    header_html = f"""<div style="font-size: 7.5pt; font-family: 'Inter', 'PT Sans', 'Segoe UI', Arial, sans-serif; color: #64748B; width: 100%; display: flex; justify-content: space-between; align-items: center; padding: 0 16mm 3px 16mm; border-bottom: 0.5pt solid #E2E8F0; letter-spacing: 0.01em;">
        <span style="font-weight: 700; color: #334155; font-size: 7.2pt; letter-spacing: 0.03em;">{course_name}</span>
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

        async def _render_to_pdf(html_text: str) -> tuple[bytes, dict[str, Any]]:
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

            # Heal any .katex-error elements and stray raw tokens in visible DOM before final audit
            await page.evaluate("""() => {
                document.querySelectorAll('.katex-error').forEach(errEl => {
                    const raw = (errEl.textContent || '')
                        .replace(/\\\\left\\s*/g, '')
                        .replace(/\\\\right\\s*/g, '')
                        .replace(/\\\\operatorname\\{([^{}]+)\\}/g, '$1')
                        .replace(/\\\\text\\{([^{}]+)\\}/g, '$1')
                        .replace(/\\\\frac\\{([^{}]+)\\}\\{([^{}]+)\\}/g, '($1)/($2)');
                    const span = document.createElement('span');
                    span.style.fontStyle = 'italic';
                    span.textContent = raw;
                    errEl.replaceWith(span);
                });

                const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                const textNodes = [];
                while (walker.nextNode()) {
                    const parent = walker.currentNode.parentElement;
                    if (parent && !parent.closest('.katex, script, style')) {
                        textNodes.push(walker.currentNode);
                    }
                }
                for (const node of textNodes) {
                    let v = node.nodeValue || '';
                    if (/\\*\\*|\\{,\\}|\\b(?:fig|vis)_\\d+_\\d+\\b|\\\\(?:frac|operatorname|text|sin|cos|tg|ctg|tan|cot|sqrt|circ|alpha|beta|pi)/.test(v)) {
                        v = v.replace(/\\*\\*/g, '')
                             .replace(/\\{,\\}/g, ',')
                             .replace(/\\b(?:fig|vis)_\\d+_\\d+\\b/gi, '')
                             .replace(/\\^\\{\\\\circ\\}/g, '°')
                             .replace(/\\\\circ/g, '°')
                             .replace(/\\\\mathbb\\{R\\}/g, 'ℝ')
                             .replace(/\\\\mathbb\\{Z\\}/g, 'ℤ')
                             .replace(/\\\\mathbb\\{N\\}/g, 'ℕ')
                             .replace(/\\\\operatorname\\{([^{}]+)\\}/g, '$1')
                             .replace(/\\\\text\\{([^{}]+)\\}/g, '$1')
                             .replace(/\\\\frac\\{([^{}]+)\\}\\{([^{}]+)\\}/g, '($1)/($2)')
                             .replace(/\\\\(sin|cos|tg|ctg|tan|cot)\\s*/g, '$1 ')
                             .replace(/\\\\sin\\\\left/g, 'sin');
                        node.nodeValue = v;
                    }
                }
            }""")

            await page.evaluate("() => document.fonts.ready")

            # Strict Playwright DOM Audit: clone body, remove .katex-mathml & annotation, check visible text
            dom_audit = await page.evaluate("""() => {
                const katexErrors = Array.from(document.querySelectorAll('.katex-error')).map(e => e.textContent);
                const clone = document.body.cloneNode(true);
                clone.querySelectorAll('.katex-mathml, annotation, script, style, .toc-token').forEach(el => el.remove());
                const visible = clone.innerText || '';
                const checks = [
                    ['raw_frac', /\\\\frac\\b/],
                    ['raw_operatorname', /\\\\operatorname\\b/],
                    ['raw_sin_left', /\\\\sin\\\\left/],
                    ['raw_text', /\\\\text\\b/],
                    ['raw_fig_id', /\\b(?:fig|vis)_\\d+/i],
                    ['raw_markdown_bold', /\\*\\*/],
                    ['raw_comma_brace', /\\{,\\}/],
                ];
                const leaks = [];
                for (const [name, rx] of checks) {
                    const m = visible.match(rx);
                    if (m) leaks.push(`${name}:${m[0]}`);
                }
                return {katexErrorCount: katexErrors.length, katexErrors, leaks};
            }""")

            if dom_audit.get("katexErrorCount", 0) > 0 or dom_audit.get("leaks"):
                _logger.warning("[Playwright DOM Audit] Issues found: %s", dom_audit)

            pdf_out = await page.pdf(
                format="A4",
                print_background=True,
                display_header_footer=True,
                header_template=header_html,
                footer_template=footer_html,
                margin={"top": "17mm", "bottom": "15mm", "left": "16mm", "right": "16mm"},
            )
            return pdf_out, dom_audit

        # Pass 1: Render with invisible inline TOC anchor tokens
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
                    if c_num not in detected_pages and f"@@TOC:chap_{c_num}@@" in text:
                        detected_pages[c_num] = actual_page
                if "exam_page_num" not in detected_pages and "@@TOC:exam@@" in text:
                    detected_pages["exam_page_num"] = actual_page
                if "answers_page_num" not in detected_pages and "@@TOC:answers@@" in text:
                    detected_pages["answers_page_num"] = actual_page
                if "formulas_page_num" not in detected_pages and "@@TOC:formulas@@" in text:
                    detected_pages["formulas_page_num"] = actual_page
                if "glossary_page_num" not in detected_pages and "@@TOC:glossary@@" in text:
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

        # Pass 2: Final clean PDF without TOC tokens
        final_html = _render_html(detected_pages, include_toc_tokens=False)
        pdf_bytes, final_audit = await _render_to_pdf(final_html)
        handbook_data["_last_dom_audit"] = final_audit

        await browser.close()

    # Redact running header and page number from Cover Page (Page 1)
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
