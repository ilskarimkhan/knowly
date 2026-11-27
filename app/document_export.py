"""Multi-format document exporters: PDF, DOCX, and HTML."""

import html
import io
import os
import re
from dataclasses import dataclass
from typing import Any

import docx
import matplotlib
from docx.shared import Inches, Pt, RGBColor
from PIL import Image
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus import (
    Image as PlatypusImage,
)

from app.handbook_i18n import get_i18n_strings

# Register TrueType fonts for Cyrillic and Greek support in ReportLab
_FONT_NORMAL = "Helvetica"
_FONT_BOLD = "Helvetica-Bold"
_FONT_MONO = "Courier"

mpl_ttf_dir = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
dejavu_normal = os.path.join(mpl_ttf_dir, "DejaVuSans.ttf")
dejavu_bold = os.path.join(mpl_ttf_dir, "DejaVuSans-Bold.ttf")
dejavu_mono = os.path.join(mpl_ttf_dir, "DejaVuSansMono.ttf")

font_candidates = [
    # 1. Matplotlib bundled DejaVu fonts (guaranteed to be present cross-platform)
    (dejavu_normal, dejavu_bold, dejavu_mono),
    # 2. Linux system DejaVu
    (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    ),
    # 3. Windows system fonts
    ("arial.ttf", "arialbd.ttf", "cour.ttf"),
    ("calibri.ttf", "calibrib.ttf", "consola.ttf"),
    ("segoeui.ttf", "segoeuib.ttf", "consola.ttf"),
]

for normal, bold, mono in font_candidates:
    try:
        if os.path.exists(normal) or not normal.startswith("/"):
            pdfmetrics.registerFont(TTFont("StudyNormal", normal))
            if os.path.exists(bold) or not bold.startswith("/"):
                pdfmetrics.registerFont(TTFont("StudyBold", bold))
            else:
                pdfmetrics.registerFont(TTFont("StudyBold", normal))
            if mono and (os.path.exists(mono) or not mono.startswith("/")):
                try:
                    pdfmetrics.registerFont(TTFont("StudyMono", mono))
                    _FONT_MONO = "StudyMono"
                except Exception:
                    _FONT_MONO = "StudyNormal"
            else:
                _FONT_MONO = "StudyNormal"
            _FONT_NORMAL = "StudyNormal"
            _FONT_BOLD = "StudyBold"
            break
    except Exception:
        continue

# Ensure _FONT_MONO is a registered Unicode font if StudyNormal is registered
if _FONT_NORMAL == "StudyNormal" and _FONT_MONO == "Courier":
    _FONT_MONO = "StudyNormal"

_EMOJI_PATTERN = re.compile(
    r"[\U0001F300-\U0001FAFF\U0001F600-\U0001F64F\U0001F680-\U0001F6FF\u2600-\u27BF\u2300-\u23FF\uFE00-\uFE0F\u200D\u20E3\u25A0-\u25FF\u2B50-\u2B55\u2700-\u27BF]"
)

ALLOWED_TAG_RE = re.compile(
    r"(</?(?:b|i|u|sup|sub|font|a|br)\b[^>]*\/?>)",
    re.IGNORECASE,
)
BAD_TAG_RE = re.compile(
    r"</?(?:p|div|span|section|article|header|table|tr|td|th|ul|ol|li)\b[^>]*>",
    re.IGNORECASE,
)
POINTS_BADGE_RE = re.compile(
    r"(?<!color=[\'\"]#16a34a[\'\"]><b>)\[(\d+)\s*(?:балл(?:а|ов)?|бал|points?|marks?)\]",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SubjectThemePalette:
    primary: str  # Header and title text color
    dark: str  # Dark hero banner background
    accent: str  # Callout left accent line (2.5pt)
    tint: str  # Soft pastel background
    border: str  # Subtle box border
    badge_bg: str  # Tag badge background
    badge_text: str  # Tag badge text color

    @property
    def light(self) -> str:
        return self.tint


SUBJECT_PALETTES: dict[str, SubjectThemePalette] = {
    "Математика": SubjectThemePalette(
        primary="#1d4ed8",  # Sapphire blue
        dark="#0f172a",
        accent="#2563eb",
        tint="#f0f7ff",
        border="#bfdbfe",
        badge_bg="#dbeafe",
        badge_text="#1e40af",
    ),
    "Физика": SubjectThemePalette(
        primary="#4338ca",  # Deep Indigo
        dark="#1e1b4b",
        accent="#4f46e5",
        tint="#eef2ff",
        border="#c7d2fe",
        badge_bg="#e0e7ff",
        badge_text="#3730a3",
    ),
    "Биология": SubjectThemePalette(
        primary="#059669",  # Forest Emerald
        dark="#064e3b",
        accent="#10b981",
        tint="#ecfdf5",
        border="#a7f3d0",
        badge_bg="#d1fae5",
        badge_text="#065f46",
    ),
    "Химия": SubjectThemePalette(
        primary="#7c3aed",  # Amethyst / Violet
        dark="#3b0764",
        accent="#8b5cf6",
        tint="#f5f3ff",
        border="#ddd6fe",
        badge_bg="#ede9fe",
        badge_text="#5b21b6",
    ),
    "История": SubjectThemePalette(
        primary="#9f1239",  # Burgundy / Wine
        dark="#4c0519",
        accent="#be123c",
        tint="#fff1f2",
        border="#fecdd3",
        badge_bg="#ffe4e6",
        badge_text="#881337",
    ),
    "General": SubjectThemePalette(
        primary="#1e293b",
        dark="#0f172a",
        accent="#2563eb",
        tint="#f8fafc",
        border="#cbd5e1",
        badge_bg="#f1f5f9",
        badge_text="#334155",
    ),
}


def get_subject_palette(subject: str) -> SubjectThemePalette:
    clean_s = (subject or "").strip()
    for s_name, pal in SUBJECT_PALETTES.items():
        if s_name.lower() in clean_s.lower():
            return pal
    return SUBJECT_PALETTES["General"]


def transform_latex_fractions_balanced(text: str) -> str:
    """Transforms \\frac{numerator}{denominator} into (num / den) handling arbitrary nested braces."""
    if r"\frac{" not in text:
        return text
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        frac_idx = text.find(r"\frac{", i)
        if frac_idx == -1:
            out.append(text[i:])
            break
        out.append(text[i:frac_idx])
        start_num = frac_idx + 6
        depth = 1
        j = start_num
        while j < n and depth > 0:
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
            j += 1
        if depth != 0:
            out.append(text[frac_idx:])
            break
        num = text[start_num : j - 1]

        k = j
        while k < n and text[k].isspace():
            k += 1
        if k < n and text[k] == "{":
            start_den = k + 1
            depth = 1
            m = start_den
            while m < n and depth > 0:
                if text[m] == "{":
                    depth += 1
                elif text[m] == "}":
                    depth -= 1
                m += 1
            if depth != 0:
                out.append(text[frac_idx:])
                break
            den = text[start_den : m - 1]
            rec_num = transform_latex_fractions_balanced(num)
            rec_den = transform_latex_fractions_balanced(den)
            out.append(f"({rec_num} / {rec_den})")
            i = m
        else:
            out.append(text[frac_idx:j])
            i = j
    return "".join(out)


def latex_math_to_unicode(text: str) -> str:
    """Transforms raw LaTeX math notation into clean Unicode typography for ReportLab."""
    if not text or ("\\" not in text and "^" not in text and "_" not in text and "$" not in text):
        return text or ""
    t = transform_latex_fractions_balanced(text)
    t = re.sub(r"\\text\{([^}]+)\}", r"\1", t)
    t = re.sub(r"\\mathrm\{([^}]+)\}", r"\1", t)
    t = re.sub(r"\\mathbf\{([^}]+)\}", r"\1", t)
    t = re.sub(r"\\left|\\right", "", t)
    t = re.sub(r"\\[,;]|\\quad|\\qquad", " ", t)
    t = re.sub(r"\\sqrt\[3\]\{([^}]+)\}", r"∛(\1)", t)
    t = re.sub(r"\\sqrt\{([^}]+)\}", r"√(\1)", t)
    t = re.sub(r"\\(sin|cos|tan|cot|arcsin|arccos|arctan|ln|log|lim)\b", r"\1", t)

    greek = {
        r"\\alpha": "α",
        r"\\beta": "β",
        r"\\gamma": "γ",
        r"\\delta": "δ",
        r"\\epsilon": "ε",
        r"\\theta": "θ",
        r"\\lambda": "λ",
        r"\\mu": "μ",
        r"\\nu": "ν",
        r"\\pi": "π",
        r"\\sigma": "σ",
        r"\\tau": "τ",
        r"\\phi": "φ",
        r"\\omega": "ω",
        r"\\Delta": "Δ",
        r"\\Omega": "Ω",
    }
    for pat, rep in greek.items():
        t = re.sub(pat + r"\b", rep, t)

    # Convert composition circle between variables BEFORE replacing isolated \circ with degree:
    t = re.sub(r"([a-zA-Z0-9\)])\s*\\circ\s*([a-zA-Z0-9\(])", r"\1 ∘ \2", t)

    ops = {
        r"\\cdot": "·",
        r"\\times": "×",
        r"\\pm": "±",
        r"\\mp": "∓",
        r"\\le\b|\\leq\b": "≤",
        r"\\ge\b|\\geq\b": "≥",
        r"\\ne\b|\\neq\b": "≠",
        r"\\approx": "≈",
        r"\\equiv": "≡",
        r"\\sim": "∼",
        r"\\to\b|\\rightarrow\b": "→",
        r"\\leftarrow\b": "←",
        r"\\leftrightarrow\b": "↔",
        r"\\Rightarrow\b|\\implies\b": "⇒",
        r"\\Leftarrow\b": "⇐",
        r"\\Leftrightarrow\b|\\iff\b": "⇔",
        r"\\infty": "∞",
        r"\\in\b": "∈",
        r"\\notin\b": "∉",
        r"\\subset\b": "⊂",
        r"\\subseteq\b": "⊆",
        r"\\cup\b": "∪",
        r"\\cap\b": "∩",
        r"\\forall\b": "∀",
        r"\\exists\b": "∃",
        r"\\emptyset\b|\\varnothing\b": "∅",
        r"\\parallel\b": "∥",
        r"\\perp\b": "⟂",
        r"\\angle\b": "∠",
        r"\\triangle\b": "△",
        r"\\circ\b": "°",
        r"\\degree\b": "°",
        r"\\dots\b|\\ldots\b|\\cdots\b": "…",
        r"\\mathbb\{R\}|\\mathbf\{R\}": "ℝ",
        r"\\mathbb\{Z\}|\\mathbf\{Z\}": "ℤ",
        r"\\mathbb\{N\}|\\mathbf\{N\}": "ℕ",
        r"\\mathbb\{Q\}|\\mathbf\{Q\}": "ℚ",
        r"\\mathbb\{C\}|\\mathbf\{C\}": "ℂ",
    }
    for pat, rep in ops.items():
        t = re.sub(pat, rep, t)

    # Clean up escaped spaces '\ ' -> ' '
    t = re.sub(r"\\\s+", " ", t)

    # Superscripts
    sup_map = {
        "0": "⁰",
        "1": "¹",
        "2": "²",
        "3": "³",
        "4": "⁴",
        "5": "⁵",
        "6": "⁶",
        "7": "⁷",
        "8": "⁸",
        "9": "⁹",
        "+": "⁺",
        "-": "⁻",
        "n": "ⁿ",
        "x": "ˣ",
        "k": "ᵏ",
    }
    for k, v in sup_map.items():
        t = re.sub(rf"\^{k}\b|\^\{{{k}\}}", v, t)

    # General complex superscript: x^{2k+1} -> x<sup>2k+1</sup>, f^{-1} -> f<sup>-1</sup>
    t = re.sub(r"\^\{([^\}]+)\}", r"<sup>\1</sup>", t)

    # Subscripts
    sub_map = {
        "0": "₀",
        "1": "₁",
        "2": "₂",
        "3": "₃",
        "4": "₄",
        "5": "₅",
        "6": "₆",
        "7": "₇",
        "8": "₈",
        "9": "₉",
        "+": "₊",
        "-": "₋",
        "x": "ₓ",
        "y": "ᵧ",
        "k": "ₖ",
        "n": "ₙ",
        "i": "ᵢ",
    }
    for k, v in sub_map.items():
        t = re.sub(rf"_{k}\b|_\{{{k}\}}", v, t)

    # General complex subscript: a_{n+1} -> a<sub>n+1</sub>
    t = re.sub(r"_\{([^\}]+)\}", r"<sub>\1</sub>", t)

    t = t.replace("$$", "").replace("$", "")
    return t


def _strip_emojis(text: str) -> str:
    """Replaces or strips supplementary-plane colour emojis into clean typographic text."""
    if not text:
        return ""
    cleaned = _EMOJI_PATTERN.sub("", text)
    cleaned = re.sub(r" {2,}", " ", cleaned)
    return cleaned.strip()


def clean_markup_to_reportlab_xml(text: str) -> str:
    r"""Safely converts Markdown, HTML and exam points to valid ReportLab Paragraph XML.

    - Strips emojis completely (Zero-Tofu).
    - Converts raw LaTeX math notation (\tan, \pi, \frac, \sqrt) into clean Unicode math.
    - Unescapes existing HTML to normalize entities.
    - Strips unsupported HTML containers (p, div, span, table, etc.).
    - Tokenizes allowed ReportLab inline tags (b, i, u, font, sup, sub, br).
    - Escapes raw XML characters (&, <, >) in text segments.
    - Converts Markdown **bold**, *italic*, `code` to ReportLab tags.
    - Formats [1 балл] / [2 балла] into emerald score badges.
    - Normalizes newlines (\r\n, \n) into <br/>.
    - Balances unclosed tags to prevent ReportLab XML parsing errors.
    """
    if not text:
        return ""

    t = _strip_emojis(html.unescape(str(text)))
    t = latex_math_to_unicode(t)
    t = re.sub(r"<code>(.+?)</code>", r"`\1`", t, flags=re.IGNORECASE)
    t = BAD_TAG_RE.sub("", t)

    parts = ALLOWED_TAG_RE.split(t)
    out_parts: list[str] = []
    tag_stack: list[str] = []

    for i, part in enumerate(parts):
        if not part:
            continue
        if i % 2 == 0:
            # Text segment: escape XML entities first
            esc = part.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            # Markdown bold **text**
            esc = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc)
            # Markdown italic *text* (excluding standalone bullets)
            esc = re.sub(r"(?<!\*)\*([^\*\n]+?)\*(?!\*)", r"<i>\1</i>", esc)
            # Markdown inline code `text`
            esc = re.sub(
                r"`(.+?)`",
                rf'<font face="{_FONT_MONO}" color="#2563eb"><b>\1</b></font>',
                esc,
            )
            # Exam marks [1 балл] -> emerald badge
            esc = POINTS_BADGE_RE.sub(r'<font color="#16a34a"><b>[\1 балл]</b></font>', esc)
            # Linebreaks
            esc = esc.replace("\r\n", "\n").replace("\n", "<br/>")
            out_parts.append(esc)
        else:
            # Tag segment
            tag_low = part.lower().strip()
            if tag_low in ("<br>", "<br/>", "<br />"):
                out_parts.append("<br/>")
            elif tag_low.startswith("</"):
                m = re.match(r"</([a-z]+)", tag_low)
                if m:
                    name = m.group(1)
                    if name in tag_stack:
                        while tag_stack and tag_stack[-1] != name:
                            out_parts.append(f"</{tag_stack.pop()}>")
                        if tag_stack:
                            tag_stack.pop()
                            out_parts.append(f"</{name}>")
            else:
                m = re.match(r"<([a-z]+)", tag_low)
                if m:
                    tag_stack.append(m.group(1))
                    out_parts.append(part)

    while tag_stack:
        out_parts.append(f"</{tag_stack.pop()}>")

    res = "".join(out_parts)
    return re.sub(r"(?:<br/>\s*){3,}", "<br/><br/>", res)


def _md_to_reportlab(text: str) -> str:
    """Safely convert light markdown (bold, code) to ReportLab XML tags, stripping emojis and using Unicode mono font."""
    return clean_markup_to_reportlab_xml(text)


def truncate_str_to_width(text: str, font_name: str, font_size: float, max_w: float) -> str:
    """Truncates text with ellipsis if its rendered width exceeds max_w."""
    if not text:
        return ""
    if pdfmetrics.stringWidth(text, font_name, font_size) <= max_w:
        return text
    ell = "..."
    t = text
    while t and pdfmetrics.stringWidth(t + ell, font_name, font_size) > max_w:
        t = t[:-1].rstrip()
    return (t + ell) if t else ""


# Page layout geometry for standard A4 (595.27 x 841.89 pt with 36 pt margins)
USABLE_WIDTH = 523.27
INNER_CALLOUT_WIDTH = 499.27


class EducationalNumberedCanvas(canvas.Canvas):
    """Two-pass canvas calculating total page count ('Стр. X из Y') and running header/footer.

    Suppresses headers and footers on the cover page (page 1) and renders professional
    academic running headers and footers on pages 2+.
    """

    doc_subject: str = "Knowly AI"
    doc_topic: str = "Учебное пособие"
    doc_standard: str = "ТЖБ / СОЧ / ҰБТ стандарты"
    doc_language: str = "kz"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.draw_page_decorations(num_pages)
            super().showPage()
        super().save()

    def draw_page_decorations(self, total_pages: int):
        # Suppress running headers and footers on Cover Page (Page 1)
        if self._pageNumber == 1 and total_pages > 1:
            return

        self.saveState()
        page_w, page_h = A4
        left_m = 36.0
        right_m = page_w - 36.0

        # --- Running Header (Top) ---
        avail_w = right_m - left_m
        min_gap = 20.0

        # Right header (curriculum standard) occupies up to 38% of available width
        max_right = avail_w * 0.38
        std_clean = truncate_str_to_width(
            _strip_emojis(self.doc_standard), _FONT_NORMAL, 8.0, max_right
        )
        w_right = pdfmetrics.stringWidth(std_clean, _FONT_NORMAL, 8.0)

        self.setFont(_FONT_NORMAL, 8.0)
        self.setFillColor(colors.HexColor("#64748b"))
        self.drawRightString(right_m, page_h - 25, std_clean)

        # Left header (subject · topic) takes remaining width with guaranteed gap
        max_left = max(avail_w - w_right - min_gap, 100.0)
        subj_clean = _strip_emojis(self.doc_subject)
        topic_clean = _strip_emojis(self.doc_topic)
        topic_clean = re.sub(
            rf"^{re.escape(subj_clean)}\s*[:·-]?\s*", "", topic_clean, flags=re.IGNORECASE
        ).strip()
        header_left = truncate_str_to_width(
            f"{subj_clean} · {topic_clean}" if topic_clean else subj_clean,
            _FONT_BOLD,
            8.5,
            max_left,
        )

        self.setFont(_FONT_BOLD, 8.5)
        self.setFillColor(colors.HexColor("#475569"))
        self.drawString(left_m, page_h - 25, header_left)

        self.setStrokeColor(colors.HexColor("#cbd5e1"))
        self.setLineWidth(0.6)
        self.line(left_m, page_h - 29, right_m, page_h - 29)

        # --- Running Footer (Bottom) ---
        self.setStrokeColor(colors.HexColor("#e2e8f0"))
        self.setLineWidth(0.6)
        self.line(left_m, 34, right_m, 34)

        self.setFont(_FONT_NORMAL, 8.5)
        self.setFillColor(colors.HexColor("#64748b"))
        footer_left = (
            "Knowly AI · Оқу-әдістемелік кеңесі"
            if getattr(self, "doc_language", "kz") == "kz"
            else "Knowly AI · Учебно-методический совет"
        )
        self.drawString(left_m, 22, footer_left)

        page_str = (
            f"{self._pageNumber} / {total_pages} бет"
            if getattr(self, "doc_language", "kz") == "kz"
            else f"Стр. {self._pageNumber} из {total_pages}"
        )
        self.setFont(_FONT_BOLD, 8.5)
        self.drawRightString(right_m, 22, page_str)

        self.restoreState()


# Backwards compatibility alias
NumberedCanvas = EducationalNumberedCanvas


def create_canvas_factory(
    subject: str = "Knowly AI",
    topic: str = "Учебное пособие",
    standard: str = "ТЖБ / СОЧ / ҰБТ",
    language: str = "kz",
):
    """Creates a bound canvasmaker class with document metadata for SimpleDocTemplate."""

    class BoundCanvas(EducationalNumberedCanvas):
        pass

    BoundCanvas.doc_subject = subject
    BoundCanvas.doc_topic = topic
    BoundCanvas.doc_standard = standard
    BoundCanvas.doc_language = language
    return BoundCanvas


def formula_bytes_to_flowable(
    png_bytes: bytes | None,
    max_width: float = 480.0,
    max_height: float = 28.0,
    dpi: float = 300.0,
    h_align: str = "CENTER",
    scale_boost: float = 0.95,
) -> PlatypusImage | None:
    """Converts 300 DPI formula PNG bytes into a proportional, tightly-cropped PlatypusImage."""
    if not png_bytes:
        return None
    try:
        with Image.open(io.BytesIO(png_bytes)) as pil_img:
            # Crop transparent margins tightly
            bbox = pil_img.getbbox()
            if not bbox:
                return None
            pad = 8
            w_px, h_px = pil_img.size
            crop_box = (
                max(0, bbox[0] - pad),
                max(0, bbox[1] - pad),
                min(w_px, bbox[2] + pad),
                min(h_px, bbox[3] + pad),
            )
            cropped = pil_img.crop(crop_box)
            c_w, c_h = cropped.size
            if c_w <= 0 or c_h <= 0:
                return None

            pt_per_px = 72.0 / dpi
            natural_w_pt = c_w * pt_per_px
            natural_h_pt = c_h * pt_per_px

            scale = scale_boost
            if natural_w_pt * scale > max_width:
                scale = max_width / natural_w_pt
            if natural_h_pt * scale > max_height:
                scale = min(scale, max_height / natural_h_pt)

            out_bytes = io.BytesIO()
            cropped.save(out_bytes, format="PNG")
            out_bytes.seek(0)

            img_flowable = PlatypusImage(
                out_bytes,
                width=natural_w_pt * scale,
                height=natural_h_pt * scale,
            )
            img_flowable.hAlign = h_align
            return img_flowable
    except Exception:
        return None


def make_callout_block(
    header_title: str,
    body_content: str | list[Any],
    bg_hex: str,
    accent_hex: str,
    title_color_hex: str | None = None,
    base_styles: dict[str, Any] | None = None,
    width: float = USABLE_WIDTH,
    header_bg_hex: str | None = None,
) -> Table:
    """Universal factory for clean, modern academic callout blocks matching the exemplar.

    - Subtle colored bold title (no heavy dark solid rectangular slabs).
    - Soft pastel background with 2.5pt solid left accent line.
    - Very thin 0.5pt outer outline (#cbd5e1).
    - Natural, airy paragraph flow.
    """
    styles = base_styles or getSampleStyleSheet()
    clean_hdr = _strip_emojis(header_title).strip()
    clean_hdr = re.sub(r"</?[a-z0-9]+[^>]*>", "", clean_hdr, flags=re.IGNORECASE).strip()

    t_color = title_color_hex or accent_hex
    hdr_style = ParagraphStyle(
        f"CalloutHdr_{accent_hex.strip('#')}",
        parent=styles["Heading3"],
        fontName=_FONT_BOLD,
        fontSize=9.5,
        leading=13.5,
        textColor=colors.HexColor(t_color),
    )

    body_style = ParagraphStyle(
        f"CalloutBody_{accent_hex.strip('#')}",
        parent=styles["Normal"],
        fontName=_FONT_NORMAL,
        fontSize=9.5,
        leading=14.0,
        textColor=colors.HexColor("#1e293b"),
    )

    cell_items: list[Any] = []
    if clean_hdr:
        cell_items.append(Paragraph(f"<b>{html.escape(clean_hdr)}</b>", hdr_style))
        cell_items.append(Spacer(1, 3))

    if isinstance(body_content, str):
        paras = body_content.strip().split("\n\n")
        for p in paras:
            cp = p.strip()
            if cp:
                cell_items.append(Paragraph(clean_markup_to_reportlab_xml(cp), body_style))
                cell_items.append(Spacer(1, 3))
        if cell_items and isinstance(cell_items[-1], Spacer):
            cell_items.pop()
    elif isinstance(body_content, list):
        for item in body_content:
            if isinstance(item, str):
                cell_items.append(Paragraph(clean_markup_to_reportlab_xml(item), body_style))
                cell_items.append(Spacer(1, 3))
            else:
                cell_items.append(item)
        if cell_items and isinstance(cell_items[-1], Spacer):
            cell_items.pop()

    tbl = Table([[cell_items]], colWidths=[width])
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(bg_hex)),
                ("LINEBEFORE", (0, 0), (0, -1), 2.5, colors.HexColor(accent_hex)),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    return tbl


def make_worked_example_card(
    example_num: int | str,
    title: str,
    problem_statement: str,
    solution_steps: list[Any],
    final_answer: str,
    pitfall_warning: str = "",
    marks: int = 2,
    language: str = "kz",
    base_styles: dict[str, Any] | None = None,
    width: float = USABLE_WIDTH,
) -> Table:
    """Renders a worked example card matching the 38-page exemplar.

    - Pure white card background (#ffffff) with subtle 0.75pt border (#cbd5e1).
    - 3.0pt emerald left accent line (#059669).
    - Top header: Emerald bold title + right-aligned orange marks badge [2 балла].
    - Problem statement in clear typography.
    - Solution: 'Шешуі.' in italic green with clear steps and descriptors.
    - Final answer: 'Жауабы:' in bold emerald/slate.
    """
    from app.handbook_i18n import get_i18n_strings

    i18n = get_i18n_strings(language)
    points_word = "балла" if language == "ru" else "балл"
    if marks in (1,):
        points_word = "балл" if language == "ru" else "балл"
    elif marks >= 5:
        points_word = "баллов" if language == "ru" else "балл"

    clean_t = _strip_emojis(title).strip()
    clean_t = re.sub(
        r"^(?:типтік есеп|типовая задача|мысал|пример)\s*:\s*", "", clean_t, flags=re.IGNORECASE
    )

    hdr_left_s = ParagraphStyle(
        "ExHdrLeft",
        fontName=_FONT_BOLD,
        fontSize=10.0,
        leading=13.5,
        textColor=colors.HexColor("#059669"),
    )
    hdr_right_s = ParagraphStyle(
        "ExHdrRight",
        fontName=_FONT_BOLD,
        fontSize=9.5,
        leading=13.5,
        alignment=2,  # Right-aligned
        textColor=colors.HexColor("#ea580c"),
    )

    lbl = i18n.get("worked_example_label", "Мысал")
    ex_hdr_text = (
        f"<b>{lbl} {example_num} — {html.escape(clean_t)}</b>"
        if clean_t
        else f"<b>{lbl} {example_num}</b>"
    )
    p_hdr_left = Paragraph(ex_hdr_text, hdr_left_s)
    p_hdr_right = Paragraph(f"<b>[{marks} {points_word}]</b>", hdr_right_s)

    card_inner_w = width - 20
    col_w_r = 75.0
    col_w_l = card_inner_w - col_w_r
    hdr_tbl = Table([[p_hdr_left, p_hdr_right]], colWidths=[col_w_l, col_w_r])
    hdr_tbl.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )

    body_s = ParagraphStyle(
        "ExBody",
        fontName=_FONT_NORMAL,
        fontSize=9.5,
        leading=13.8,
        textColor=colors.HexColor("#1e293b"),
    )
    sol_hdr_s = ParagraphStyle(
        "ExSolHdr",
        fontName=_FONT_BOLD,
        fontSize=9.5,
        leading=13.5,
        textColor=colors.HexColor("#047857"),
    )

    cell_flowables: list[Any] = [hdr_tbl, Spacer(1, 4)]

    # Problem statement
    cell_flowables.append(Paragraph(clean_markup_to_reportlab_xml(problem_statement), body_s))
    cell_flowables.append(Spacer(1, 4))

    # Solution
    sol_label = i18n.get("solution_label", "Шешуі.")
    cell_flowables.append(Paragraph(f"<i><b>{sol_label}</b></i>", sol_hdr_s))
    cell_flowables.append(Spacer(1, 2))

    for st in solution_steps:
        st_num = getattr(st, "step_number", None) or ""
        st_desc = getattr(st, "description", None) or str(st)
        st_desc_clean = clean_markup_to_reportlab_xml(st_desc)
        st_grad = getattr(st, "grading_descriptor", "")
        if re.search(
            r"^(?:вычисления по шагу|қадам бойынша есептеу)\s*\d*", st_grad, flags=re.IGNORECASE
        ):
            st_grad = ""
        st_mark = getattr(st, "allocated_marks", None)
        step_pts_word = "балл"
        if language == "ru" and st_mark:
            if st_mark == 1:
                step_pts_word = "балл"
            elif 2 <= st_mark <= 4:
                step_pts_word = "балла"
            else:
                step_pts_word = "баллов"

        mark_badge = (
            f' <font color="#16a34a"><b>[{st_mark} {step_pts_word}]</b></font>' if st_mark else ""
        )
        grad_txt = f" <i>({html.escape(st_grad)})</i>" if st_grad else ""
        step_word = i18n.get("step_prefix", "Қадам")
        step_prefix = f"<b>{step_word} {st_num}:</b> " if st_num else "• "
        cell_flowables.append(
            Paragraph(f"{step_prefix}{st_desc_clean}{grad_txt}{mark_badge}", body_s)
        )

    # Final Answer
    if final_answer:
        ans_lbl = i18n.get("final_answer_label", "Жауабы:")
        cell_flowables.append(Spacer(1, 3))
        ans_clean = clean_markup_to_reportlab_xml(final_answer)
        cell_flowables.append(Paragraph(f"<b>{ans_lbl}</b> <b>{ans_clean}</b>", body_s))

    # Pitfall warning (clean typographic formatting without emoji tofu)
    if pitfall_warning:
        pit_lbl = i18n.get("pitfall_warning_label", "Ескерту:")
        cell_flowables.append(Spacer(1, 3))
        pit_clean = clean_markup_to_reportlab_xml(pitfall_warning)
        pit_s = ParagraphStyle(
            "ExPit",
            fontName=_FONT_NORMAL,
            fontSize=8.5,
            leading=12.0,
            textColor=colors.HexColor("#b91c1c"),
        )
        cell_flowables.append(Paragraph(f"<i><b>[{pit_lbl}]</b> {pit_clean}</i>", pit_s))

    card_tbl = Table([[cell_flowables]], colWidths=[width])
    card_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#ffffff")),
                ("LINEBEFORE", (0, 0), (0, -1), 3.0, colors.HexColor("#059669")),
                ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#cbd5e1")),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    return card_tbl


def make_section_header_flowables(
    sec_num: str | int,
    sec_title: str,
    objective_code: str = "",
    objective_desc: str = "",
    palette: SubjectThemePalette | None = None,
    base_styles: dict[str, Any] | None = None,
    width: float = USABLE_WIDTH,
) -> list[Any]:
    """Builds a cohesive section header matching the 38-page exemplar.

    - Square primary badge: [ N ] in solid teal/primary with white text.
    - Large bold section title beside the badge.
    - Full-width colored divider rule underneath.
    - Subtle objectives box with orange code badge [10.5.1.1] + description.
    """
    primary_hex = palette.primary if palette else "#0e7490"

    # 1. Badge + Title
    badge_style = ParagraphStyle(
        "SecBadge",
        fontName=_FONT_BOLD,
        fontSize=11.5,
        leading=14,
        alignment=1,  # Centered
        textColor=colors.white,
    )
    title_style = ParagraphStyle(
        "SecTitle",
        fontName=_FONT_BOLD,
        fontSize=14.0,
        leading=17.5,
        textColor=colors.HexColor(primary_hex),
    )

    clean_t = _strip_emojis(sec_title).strip()
    p_badge = Paragraph(f"<b>{sec_num}</b>", badge_style)
    p_title = Paragraph(f"<b>{html.escape(clean_t)}</b>", title_style)

    badge_w = 26.0
    gap_w = 8.0
    title_w = width - badge_w - gap_w

    title_tbl = Table([[p_badge, "", p_title]], colWidths=[badge_w, gap_w, title_w])
    title_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, 0), colors.HexColor(primary_hex)),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("ALIGN", (0, 0), (0, 0), "CENTER"),
                ("LEFTPADDING", (0, 0), (0, 0), 2),
                ("RIGHTPADDING", (0, 0), (0, 0), 2),
                ("TOPPADDING", (0, 0), (0, 0), 4),
                ("BOTTOMPADDING", (0, 0), (0, 0), 4),
                ("LEFTPADDING", (1, 0), (-1, -1), 0),
                ("RIGHTPADDING", (1, 0), (-1, -1), 0),
                ("TOPPADDING", (1, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (1, 0), (-1, -1), 0),
            ]
        )
    )

    flowables: list[Any] = [
        title_tbl,
        Spacer(1, 4),
        HRFlowable(width="100%", thickness=1.2, color=colors.HexColor(primary_hex), spaceAfter=6),
    ]

    # 2. Objectives Box (if provided)
    if objective_code or objective_desc:
        obj_s = ParagraphStyle(
            "SecObj",
            fontName=_FONT_NORMAL,
            fontSize=9.0,
            leading=13.0,
            textColor=colors.HexColor("#334155"),
        )
        obj_code_part = (
            f'<font color="#ea580c"><b>[{html.escape(_strip_emojis(objective_code))}]</b></font> '
            if objective_code
            else ""
        )
        obj_desc_part = clean_markup_to_reportlab_xml(objective_desc)
        p_obj = Paragraph(f"{obj_code_part}{obj_desc_part}", obj_s)

        obj_tbl = Table([[p_obj]], colWidths=[width])
        obj_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
                    ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        flowables.append(obj_tbl)
        flowables.append(Spacer(1, 6))

    return flowables


def make_formula_callout(
    title: str,
    latex_code: str,
    explanation: str = "",
    variables_info: str = "",
    base_styles: dict[str, Any] | None = None,
    width: float = USABLE_WIDTH,
) -> Table:
    """Renders a math or chemical formula callout using 300 DPI Matplotlib vector PNG with text fallback."""
    from app.presentation_generator import render_latex_formula

    styles = base_styles or getSampleStyleSheet()
    t_style = ParagraphStyle(
        "FTitle",
        parent=styles["Normal"],
        fontName=_FONT_BOLD,
        fontSize=10.0,
        leading=13.5,
        textColor=colors.HexColor("#1e40af"),
    )
    sub_style = ParagraphStyle(
        "FSub",
        parent=styles["Normal"],
        fontName=_FONT_NORMAL,
        fontSize=9.0,
        leading=13.0,
        textColor=colors.HexColor("#475569"),
    )

    clean_t = _strip_emojis(title).strip()
    clean_t = re.sub(r"</?[a-z0-9]+[^>]*>", "", clean_t, flags=re.IGNORECASE).strip()
    cell_items: list[Any] = [Paragraph(f"<b>{html.escape(clean_t)}</b>", t_style), Spacer(1, 3)]

    # 300 DPI LaTeX rendering at academic 15pt base size
    latex_png = render_latex_formula(latex_code, color="#1e3a8a", fontsize=15, dpi=300)
    formula_img = formula_bytes_to_flowable(
        latex_png, max_width=INNER_CALLOUT_WIDTH, max_height=28.0, scale_boost=0.95
    )

    if formula_img:
        cell_items.append(formula_img)
    else:
        # High-contrast readable fallback
        code_s = ParagraphStyle(
            "FCode",
            parent=styles["Normal"],
            fontName=_FONT_BOLD,
            fontSize=10.5,
            leading=14,
            textColor=colors.HexColor("#1e3a8a"),
        )
        cell_items.append(Paragraph(f"<code>{html.escape(latex_code)}</code>", code_s))

    if explanation:
        cell_items.append(Spacer(1, 2))
        cell_items.append(
            Paragraph(f"<i>{clean_markup_to_reportlab_xml(explanation)}</i>", sub_style)
        )
    if variables_info:
        cell_items.append(Spacer(1, 2))
        cell_items.append(Paragraph(clean_markup_to_reportlab_xml(variables_info), sub_style))

    tbl = Table([[cell_items]], colWidths=[width])
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
                ("LINEBEFORE", (0, 0), (0, -1), 2.5, colors.HexColor("#2563eb")),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return tbl


def make_quiz_callout(
    header_title: str,
    question_and_options_html: str,
    base_styles: dict[str, Any] | None = None,
    width: float = USABLE_WIDTH,
) -> Table:
    """Renders a self-check quiz card with a dark header bar and soft slate body."""
    styles = base_styles or getSampleStyleSheet()
    hdr_style = ParagraphStyle(
        "QuizHdr",
        parent=styles["Normal"],
        fontName=_FONT_BOLD,
        fontSize=9.0,
        leading=12.5,
        textColor=colors.white,
    )
    body_style = ParagraphStyle(
        "QuizBody",
        parent=styles["Normal"],
        fontName=_FONT_NORMAL,
        fontSize=9.5,
        leading=14,
        textColor=colors.HexColor("#0f172a"),
    )

    clean_hdr = _strip_emojis(header_title).strip()
    clean_hdr = re.sub(r"</?[a-z0-9]+[^>]*>", "", clean_hdr, flags=re.IGNORECASE).strip().upper()

    p_hdr = Paragraph(f"<b>{html.escape(clean_hdr)}</b>", hdr_style)
    p_body = Paragraph(clean_markup_to_reportlab_xml(question_and_options_html), body_style)

    quiz_table = Table([[p_hdr], [p_body]], colWidths=[width])
    quiz_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
                ("BACKGROUND", (0, 1), (-1, 1), colors.HexColor("#f8fafc")),
                ("BOX", (0, 0), (-1, -1), 1.0, colors.HexColor("#1e293b")),
                ("LINEBEFORE", (0, 1), (0, 1), 3.5, colors.HexColor("#3b82f6")),
                ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, 0), 4),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 4),
                ("TOPPADDING", (0, 1), (-1, 1), 6),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 6),
            ]
        )
    )
    return quiz_table


def build_scientific_figure_block(
    img_bytes: bytes,
    caption: str = "",
    source: str | None = None,
    width: float = USABLE_WIDTH,
    language: str = "kz",
) -> Table | None:
    """Renders a verified scientific diagram or photo with caption and academic source."""
    if not img_bytes:
        return None
    try:
        with Image.open(io.BytesIO(img_bytes)) as pil_img:
            w_px, h_px = pil_img.size
            if w_px <= 0 or h_px <= 0:
                return None
            max_w, max_h = width - 24, 180.0
            scale = min(max_w / w_px, max_h / h_px, 1.0)
            img_flowable = PlatypusImage(
                io.BytesIO(img_bytes), width=w_px * scale, height=h_px * scale
            )
            img_flowable.hAlign = "CENTER"

        caption_s = ParagraphStyle(
            "FigCap",
            fontName=_FONT_BOLD,
            fontSize=8.5,
            leading=11.5,
            alignment=1,
            textColor=colors.HexColor("#334155"),
        )
        src_s = ParagraphStyle(
            "FigSrc",
            fontName=_FONT_NORMAL,
            fontSize=7.5,
            leading=10.0,
            alignment=1,
            textColor=colors.HexColor("#64748b"),
        )

        fig_prefix = "Рис. 1:" if language == "ru" else "Сурет 1:"
        src_prefix = "Источник:" if language == "ru" else "Дереккөз:"
        raw_cap = caption or (
            "научная схема и модель явления"
            if language == "ru"
            else "ғылыми сұлбасы мен құбылыс моделі"
        )
        eff_caption = re.sub(
            r"^(?:рис(?:унок)?|сурет)\s*\d*\s*[:.]\s*", "", raw_cap, flags=re.IGNORECASE
        ).strip()
        eff_source = source or (
            "Построено расчётным методом (Python / Matplotlib)"
            if language == "ru"
            else "Есептеу әдісімен салынған (Python / Matplotlib)"
        )

        content = [
            img_flowable,
            Spacer(1, 4),
            Paragraph(f"<b>{fig_prefix}</b> {html.escape(_strip_emojis(eff_caption))}", caption_s),
            Paragraph(f"<i>{src_prefix} {html.escape(_strip_emojis(eff_source))}</i>", src_s),
        ]
        t = Table([[content]], colWidths=[width])
        t.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
                    ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#cbd5e1")),
                    ("TOPPADDING", (0, 0), (-1, -1), 8),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("LEFTPADDING", (0, 0), (-1, -1), 10),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ]
            )
        )
        return t
    except Exception:
        return None


def build_trilingual_glossary_table(
    terms: list[tuple[str, str, str]],
    width: float = USABLE_WIDTH,
) -> Table:
    """Builds a 3-column zebra-striped academic terminology glossary (KZ / RU / EN)."""
    hdr_style = ParagraphStyle(
        "GlossaryHdr",
        fontName=_FONT_BOLD,
        fontSize=9.5,
        leading=12,
        textColor=colors.white,
    )
    body_kz = ParagraphStyle(
        "GlossaryKZ",
        fontName=_FONT_BOLD,
        fontSize=9.0,
        leading=12.5,
        textColor=colors.HexColor("#0f172a"),
    )
    body_ru = ParagraphStyle(
        "GlossaryRU",
        fontName=_FONT_NORMAL,
        fontSize=9.0,
        leading=12.5,
        textColor=colors.HexColor("#334155"),
    )
    body_en = ParagraphStyle(
        "GlossaryEN",
        fontName=_FONT_NORMAL,
        fontSize=9.0,
        leading=12.5,
        textColor=colors.HexColor("#2563eb"),
    )

    table_data = [
        [
            Paragraph("<b>Қазақша (KZ)</b>", hdr_style),
            Paragraph("<b>Русский (RU)</b>", hdr_style),
            Paragraph("<b>English (EN)</b>", hdr_style),
        ]
    ]

    for kz, ru, en in terms:
        table_data.append(
            [
                Paragraph(html.escape(kz), body_kz),
                Paragraph(html.escape(ru), body_ru),
                Paragraph(html.escape(en), body_en),
            ]
        )

    col_w = width / 3.0
    col_widths = [col_w, col_w, width - (col_w * 2.0)]
    t = Table(table_data, colWidths=col_widths, repeatRows=1)
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
                ("TOPPADDING", (0, 0), (-1, 0), 6),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
                (
                    "ROWBACKGROUNDS",
                    (0, 1),
                    (-1, -1),
                    [colors.HexColor("#ffffff"), colors.HexColor("#f8fafc")],
                ),
                ("BOX", (0, 0), (-1, -1), 1.0, colors.HexColor("#cbd5e1")),
                ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 1), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 1), (-1, -1), 5),
            ]
        )
    )
    return t


def build_cover_page(
    subject: str,
    grade: str,
    title: str,
    subtitle: str,
    tags: list[str],
    cover_image_bytes: bytes | None = None,
    academic_standard: str = "ҚР Оқу-ағарту министрлігі · ТЖБ / СОЧ / ҰБТ",
    exam_type: str = "ТЖБ (СОЧ)",
    language: str = "kz",
) -> list[Any]:
    """Renders a publishing-grade textbook cover page with hero banner and metadata, ending in PageBreak."""
    story: list[Any] = []
    i18n = get_i18n_strings(language)
    palette = get_subject_palette(subject)

    badge_style = ParagraphStyle(
        "CoverBadge",
        fontName=_FONT_BOLD,
        fontSize=10,
        leading=13,
        textColor=colors.HexColor("#38bdf8"),
        spaceAfter=8,
    )
    title_style = ParagraphStyle(
        "CoverTitle",
        fontName=_FONT_BOLD,
        fontSize=21,
        leading=25,
        textColor=colors.white,
        spaceAfter=8,
    )
    sub_style = ParagraphStyle(
        "CoverSub",
        fontName=_FONT_NORMAL,
        fontSize=10.5,
        leading=14.5,
        textColor=colors.HexColor("#cbd5e1"),
        spaceAfter=10,
    )
    tag_style = ParagraphStyle(
        "CoverTag",
        fontName=_FONT_BOLD,
        fontSize=8.5,
        leading=11.5,
        textColor=colors.HexColor("#93c5fd"),
    )

    clean_subj = _strip_emojis(subject).upper()
    grade_str = str(grade).strip()
    if grade_str.isdigit():
        clean_grade = f"{grade_str}{i18n['grade_suffix']}"
    else:
        clean_grade = _strip_emojis(grade_str).upper()
    badge_text = f"{clean_subj} · {clean_grade} · {exam_type.upper()} {i18n['cover_badge_label']}"

    tag_items = [t.strip("# ") for t in tags[:6]] if tags else []
    tag_str = " · ".join(tag_items)

    hero_cell_flowables = [
        Paragraph(html.escape(badge_text), badge_style),
        Paragraph(html.escape(_strip_emojis(title)), title_style),
    ]
    if subtitle:
        hero_cell_flowables.append(Paragraph(html.escape(_strip_emojis(subtitle)), sub_style))
    if tag_str:
        hero_cell_flowables.append(Paragraph(html.escape(tag_str), tag_style))

    hero_table = Table([[hero_cell_flowables]], colWidths=[USABLE_WIDTH])
    hero_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(palette.dark)),
                ("LEFTPADDING", (0, 0), (-1, -1), 18),
                ("RIGHTPADDING", (0, 0), (-1, -1), 18),
                ("TOPPADDING", (0, 0), (-1, -1), 18),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 18),
            ]
        )
    )
    story.append(hero_table)

    # Orange accent bar directly below hero banner (matching exemplar Page 1)
    story.append(
        HRFlowable(width="100%", thickness=4.0, color=colors.HexColor("#ea580c"), spaceAfter=10)
    )

    # Hero illustration / overview chart (if provided or auto-generated)
    if not cover_image_bytes:
        try:
            from app.academic_plotter import generate_cover_overview_image

            cover_image_bytes = generate_cover_overview_image(subject, title, language)
        except Exception:
            cover_image_bytes = None

    if cover_image_bytes:
        cover_img = formula_bytes_to_flowable(
            cover_image_bytes,
            max_width=USABLE_WIDTH,
            max_height=240.0,
            dpi=300.0,
        )
        if cover_img:
            story.append(cover_img)
            story.append(Spacer(1, 10))

    # Two-column academic metadata card
    meta_style = ParagraphStyle(
        "CoverMeta",
        fontName=_FONT_NORMAL,
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#475569"),
    )
    half_w = USABLE_WIDTH / 2.0
    meta_data = [
        [
            Paragraph(
                f"<b>{i18n['cover_author_label']}</b> {i18n['cover_author_val']}", meta_style
            ),
            Paragraph(
                f"<b>{i18n['cover_standard_label']}</b> {html.escape(academic_standard)}",
                meta_style,
            ),
        ],
        [
            Paragraph(f"<b>{i18n['cover_level_label']}</b> {i18n['cover_level_val']}", meta_style),
            Paragraph(
                f"<b>{i18n['cover_doc_type_label']}</b> {i18n['cover_doc_type_val']}", meta_style
            ),
        ],
    ]
    meta_table = Table(meta_data, colWidths=[half_w, USABLE_WIDTH - half_w])
    meta_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
                ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#e2e8f0")),
                ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#f1f5f9")),
                ("LEFTPADDING", (0, 0), (-1, -1), 12),
                ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    story.append(meta_table)

    # End of Cover Page
    story.append(PageBreak())
    return story


def export_super_handbook_pdf(
    handbook: Any,
    cover_chart_png: bytes | None = None,
    theory_image_bytes: bytes | None = None,
    theory_image_caption: str | None = None,
) -> bytes:
    """Exports a complete Publishing-Grade Study Guide and Exam Handbook to PDF."""
    from app.handbook_schema import SuperHandbookSchema

    # If dict is provided, parse or adapt
    if isinstance(handbook, dict):
        try:
            h_obj = SuperHandbookSchema.model_validate(handbook)
        except Exception:
            h_obj = None
    elif isinstance(handbook, SuperHandbookSchema):
        h_obj = handbook
    else:
        h_obj = None

    if h_obj is None:
        return export_pdf(handbook if isinstance(handbook, dict) else {}, cover_chart_png)

    meta = h_obj.metadata
    subj_str = meta.subject.value if hasattr(meta.subject, "value") else str(meta.subject)
    language = getattr(meta, "language", "kz") or "kz"
    i18n = get_i18n_strings(language)
    palette = get_subject_palette(subj_str)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        rightMargin=36,
        leftMargin=36,
        topMargin=46,
        bottomMargin=46,
    )

    base_styles = getSampleStyleSheet()

    h1_style = ParagraphStyle(
        "HB_H1",
        parent=base_styles["Heading1"],
        fontName=_FONT_BOLD,
        fontSize=14,
        leading=18,
        textColor=colors.HexColor("#0f172a"),
        spaceBefore=14,
        spaceAfter=8,
        keepWithNext=True,
    )
    h2_style = ParagraphStyle(
        "HB_H2",
        parent=base_styles["Heading2"],
        fontName=_FONT_BOLD,
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#1e293b"),
        spaceBefore=10,
        spaceAfter=6,
        keepWithNext=True,
    )
    body_style = ParagraphStyle(
        "HB_Body",
        parent=base_styles["Normal"],
        fontName=_FONT_NORMAL,
        fontSize=10,
        leading=14.5,
        textColor=colors.HexColor("#334155"),
        spaceAfter=6,
    )

    story: list[Any] = []

    # 1. Title / Cover Page
    cover_flowables = build_cover_page(
        subject=subj_str,
        grade=str(meta.grade),
        title=meta.title,
        subtitle=meta.subtitle,
        tags=meta.target_tags,
        cover_image_bytes=cover_chart_png,
        academic_standard=meta.curriculum_standard or i18n["cover_standard_val"],
        exam_type=meta.exam_type,
        language=language,
    )
    story.extend(cover_flowables)

    # 2. Executive Navigation (TOC) & "Қалай оқу керек / How to study"
    story.append(Paragraph(f"<b>{i18n['toc_title']}</b>", h1_style))
    story.append(
        HRFlowable(width="100%", thickness=1.0, color=colors.HexColor("#cbd5e1"), spaceAfter=10)
    )

    # Study Tips Callout
    tips_text = i18n["how_to_study_default"]
    if h_obj.study_guide_tips:
        custom_tips = "<br/>• ".join([_strip_emojis(t) for t in h_obj.study_guide_tips])
        tips_text += f"<br/><br/><b>{i18n['guidelines_label']}</b><br/>• {custom_tips}"

    story.append(
        make_callout_block(
            i18n["how_to_study_title"],
            tips_text,
            bg_hex="#f8fafc",
            accent_hex=palette.primary,
            header_bg_hex=palette.dark,
            base_styles=base_styles,
        )
    )
    story.append(Spacer(1, 10))

    # Exam Specification Map Table
    if h_obj.exam_spec_map:
        story.append(Paragraph(f"<b>{i18n['spec_title']}</b>", h2_style))
        spec_hdr_s = ParagraphStyle(
            "SHdr", fontName=_FONT_BOLD, fontSize=8.5, textColor=colors.white
        )
        spec_cell_s = ParagraphStyle(
            "SCell",
            fontName=_FONT_NORMAL,
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor("#1e293b"),
        )
        spec_code_s = ParagraphStyle(
            "SCode",
            fontName=_FONT_BOLD,
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor(palette.primary),
        )

        spec_data = [
            [
                Paragraph(f"<b>{i18n['spec_col_code']}</b>", spec_hdr_s),
                Paragraph(f"<b>{i18n['spec_col_skill']}</b>", spec_hdr_s),
                Paragraph(f"<b>{i18n['spec_col_level']}</b>", spec_hdr_s),
                Paragraph(f"<b>{i18n['spec_col_task']}</b>", spec_hdr_s),
                Paragraph(f"<b>{i18n['spec_col_mark']}</b>", spec_hdr_s),
            ]
        ]
        for spec in h_obj.exam_spec_map:
            desc = (
                spec.description_ru or spec.description_kz
                if language == "ru"
                else spec.description_kz or spec.description_ru
            )
            spec_data.append(
                [
                    Paragraph(html.escape(_strip_emojis(spec.objective_code)), spec_code_s),
                    Paragraph(
                        html.escape(_strip_emojis(desc)),
                        spec_cell_s,
                    ),
                    Paragraph(html.escape(_strip_emojis(spec.cognitive_level)), spec_cell_s),
                    Paragraph(html.escape(_strip_emojis(spec.question_ref)), spec_cell_s),
                    Paragraph(f"<b>{spec.max_points}</b>", spec_cell_s),
                ]
            )

        spec_table = Table(spec_data, colWidths=[65, 255, 95, 65, 43.27], repeatRows=1)
        spec_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(palette.dark)),
                    (
                        "ROWBACKGROUNDS",
                        (0, 1),
                        (-1, -1),
                        [colors.white, colors.HexColor("#f8fafc")],
                    ),
                    ("LINEABOVE", (0, 0), (-1, 0), 1.2, colors.HexColor(palette.dark)),
                    ("LINEBELOW", (0, 0), (-1, 0), 1.0, colors.HexColor(palette.dark)),
                    ("LINEBELOW", (0, -1), (-1, -1), 1.2, colors.HexColor("#cbd5e1")),
                    ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            )
        )
        story.append(spec_table)
        story.append(Spacer(1, 14))

    # 3. Main Academic Sections (Continuous Flow - no forced pagebreaks)
    for i, sec in enumerate(h_obj.sections, start=1):
        if i > 1:
            story.append(Spacer(1, 10))

        # 3.0. Section Header + Objectives Box (KeepTogether - anti-orphan guarantee)
        sec_flowables = make_section_header_flowables(
            sec_num=sec.section_number,
            sec_title=sec.title,
            objective_code=sec.objective_code,
            objective_desc=getattr(sec, "learning_objectives", "") or "",
            palette=palette,
            base_styles=base_styles,
            width=USABLE_WIDTH,
        )
        story.append(KeepTogether(sec_flowables))

        # 3.1. Definitions (Subtle pastel card with 2.5pt primary accent line)
        if sec.definitions:
            def_text_parts = []
            for d in sec.definitions:
                t = _strip_emojis(d.get("term", ""))
                df = _strip_emojis(d.get("definition", ""))
                def_text_parts.append(f"• <b>{t}:</b> {df}")
            def_content = "<br/>".join(def_text_parts)
            story.append(
                make_callout_block(
                    i18n["def_title"],
                    def_content,
                    bg_hex=palette.tint,
                    accent_hex=palette.primary,
                    base_styles=base_styles,
                )
            )
            story.append(Spacer(1, 6))

        # 3.2. Theoretical text with orange subsection headings
        if sec.theory_text_md:
            for p in sec.theory_text_md.split("\n\n"):
                clean_p = p.strip()
                if not clean_p:
                    continue
                if clean_p.startswith("### ") or clean_p.startswith("## "):
                    sub_title = re.sub(r"^#{2,3}\s*", "", clean_p)
                    sub_style = ParagraphStyle(
                        "SecSubHdr",
                        fontName=_FONT_BOLD,
                        fontSize=11.5,
                        leading=15.0,
                        textColor=colors.HexColor("#ea580c"),
                        spaceBefore=4,
                        spaceAfter=3,
                        keepWithNext=True,
                    )
                    story.append(
                        Paragraph(f"<b>{html.escape(_strip_emojis(sub_title))}</b>", sub_style)
                    )
                else:
                    story.append(Paragraph(clean_markup_to_reportlab_xml(clean_p), body_style))
                    story.append(Spacer(1, 4))

            if i == 1 and theory_image_bytes:
                fig_caption = (
                    theory_image_caption or f"{sec.title} — {i18n['default_figure_caption']}"
                )
                fig_block = build_scientific_figure_block(
                    theory_image_bytes,
                    caption=fig_caption,
                    language=language,
                )
                if fig_block:
                    story.append(KeepTogether([Spacer(1, 4), fig_block, Spacer(1, 6)]))

        # 3.3. Formulas Block (Wrapped in KeepTogether)
        if sec.formulas:
            for f in sec.formulas:
                var_str = ""
                if f.variables:
                    var_str = f"<b>{i18n['variables_label']}</b> " + "; ".join(
                        [
                            f"<code>{v.symbol}</code> — {v.name_ru if language == 'ru' and v.name_ru else v.name_kz} ({v.unit})"
                            for v in f.variables
                        ]
                    )
                f_callout = make_formula_callout(
                    title=f"{'Формула' if language == 'ru' else 'Формула'}: {_strip_emojis(f.name)}",
                    latex_code=f.latex,
                    explanation=f.explanation or f.derivation_note,
                    variables_info=var_str,
                    base_styles=base_styles,
                )
                story.append(KeepTogether([f_callout, Spacer(1, 6)]))

        # 3.4. Key Laws and Rules (Lavender Callout with 2.5pt purple line)
        if sec.key_laws_and_rules:
            rule_text = "<br/>".join([f"• {_strip_emojis(r)}" for r in sec.key_laws_and_rules])
            story.append(
                make_callout_block(
                    i18n["rule_title"],
                    rule_text,
                    bg_hex="#faf5ff",
                    accent_hex="#7c3aed",
                    base_styles=base_styles,
                )
            )
            story.append(Spacer(1, 6))

        # 3.5. Pitfalls and Common Mistakes (Rose Callout with 2.5pt red line)
        if sec.pitfalls_and_traps:
            pit_text = "<br/>".join([f"• {_strip_emojis(p)}" for p in sec.pitfalls_and_traps])
            story.append(
                make_callout_block(
                    i18n["trap_title"],
                    pit_text,
                    bg_hex="#fef2f2",
                    accent_hex="#dc2626",
                    base_styles=base_styles,
                )
            )
            story.append(Spacer(1, 6))

        # 3.6. Worked Examples with Marks (Crisp White Card + Emerald Line) - Wrapped in KeepTogether
        if sec.worked_examples:
            for ex_idx, ex in enumerate(sec.worked_examples, start=1):
                card = make_worked_example_card(
                    example_num=ex_idx,
                    title=ex.title,
                    problem_statement=ex.problem_statement,
                    solution_steps=ex.solution_steps,
                    final_answer=ex.final_answer,
                    pitfall_warning=ex.pitfall_warning,
                    marks=ex.total_marks,
                    language=language,
                    base_styles=base_styles,
                    width=USABLE_WIDTH,
                )
                story.append(KeepTogether([card, Spacer(1, 8)]))

        # 3.7. Self Check Quiz - Wrapped in KeepTogether
        if sec.self_check_questions:
            q_parts = []
            for q_idx, sc in enumerate(sec.self_check_questions, start=1):
                q_parts.append(f"<b>{q_idx}. {_strip_emojis(sc.question)}</b>")
                if sc.hint:
                    q_parts.append(f"<i>{i18n['quiz_hint_label']} {_strip_emojis(sc.hint)}</i>")
                q_parts.append("")
            quiz_callout = make_quiz_callout(
                f"{i18n['quiz_title']} ({i18n['sec_label']} {sec.section_number})",
                "<br/>".join(q_parts),
                base_styles=base_styles,
            )
            story.append(KeepTogether([quiz_callout, Spacer(1, 8)]))

    # 4. Exam Simulator (ТЖБ / СОЧ Тренажер)
    if h_obj.exam_simulator:
        sim = h_obj.exam_simulator
        story.append(Spacer(1, 14))
        story.append(
            Paragraph(f"<b>{html.escape(_strip_emojis(sim.exam_title).upper())}</b>", h1_style)
        )
        story.append(
            Paragraph(
                f"<b>{i18n['sim_time_label']}</b> {sim.duration_minutes} {i18n['sim_min']} · "
                f"<b>{i18n['sim_max_marks_label']}</b> {sim.total_marks} · "
                f"<b>{i18n['sim_pass_score_label']}</b> {sim.passing_score}",
                body_style,
            )
        )
        story.append(
            HRFlowable(
                width="100%", thickness=1.2, color=colors.HexColor(palette.dark), spaceAfter=12
            )
        )

        # Section A: MCQ
        if sim.section_a_mcq:
            story.append(Paragraph(f"<b>{i18n['sec_a_title']}</b>", h2_style))
            points_word = "балл"
            for mc in sim.section_a_mcq:
                opts = "   ".join(
                    [f"<b>{k})</b> {html.escape(_strip_emojis(v))}" for k, v in mc.options.items()]
                )
                mc_mark = mc.mark if hasattr(mc, "mark") else 1
                mc_text = (
                    f"<b>№{mc.number}. [{mc.objective_code}]</b> {_strip_emojis(mc.text)} "
                    f"[{mc_mark} {points_word}]<br/>{opts}"
                )
                story.append(Paragraph(clean_markup_to_reportlab_xml(mc_text), body_style))
                story.append(Spacer(1, 4))

        # Section B: Structured Questions
        if sim.section_b_structured:
            story.append(Spacer(1, 8))
            story.append(Paragraph(f"<b>{i18n['sec_b_title']}</b>", h2_style))
            for sq in sim.section_b_structured:
                story.append(
                    Paragraph(
                        clean_markup_to_reportlab_xml(
                            f"<b>№{sq.number}. [{sq.objective_code}]</b> {_strip_emojis(sq.context_text)} "
                            f"[{sq.total_marks} {'балла' if language == 'ru' else 'балл'}]"
                        ),
                        body_style,
                    )
                )
                for sub in sq.sub_questions:
                    story.append(
                        Paragraph(
                            clean_markup_to_reportlab_xml(
                                f"&nbsp;&nbsp;&nbsp;&nbsp;<b>{html.escape(_strip_emojis(sub.sub_label))}</b> {html.escape(_strip_emojis(sub.text))} "
                                f"[{sub.allocated_marks} {'балл' if language == 'ru' else 'балл'}]"
                            ),
                            body_style,
                        )
                    )
                    story.append(Spacer(1, 2))
                story.append(Spacer(1, 6))

        # Full Solutions & Mark Scheme
        story.append(Spacer(1, 10))
        sol_title = (
            "ОТВЕТЫ И КРИТЕРИИ ОЦЕНИВАНИЯ (MARK SCHEME)"
            if language == "ru"
            else "ШЕШУЛЕРІ ЖӘНЕ БАЛЛ ҚОЮ КЕСТЕСІ (MARK SCHEME)"
        )
        story.append(Paragraph(f"<b>{sol_title}</b>", h2_style))
        sol_lines = []
        if sim.section_a_mcq:
            mc_keys = ", ".join(
                [f"<b>№{m.number}:</b> {m.correct_option}" for m in sim.section_a_mcq]
            )
            sol_lines.append(
                f"<b>{'Секция А ответы' if language == 'ru' else 'Секция А жауаптары'}:</b> {mc_keys}<br/>"
            )
        if sim.section_b_structured:
            for sq in sim.section_b_structured:
                for sub in sq.sub_questions:
                    crit = (
                        "; ".join(sub.criteria)
                        if sub.criteria
                        else (
                            "Правильное решение и вычисление"
                            if language == "ru"
                            else "Дұрыс шешім мен есептеу"
                        )
                    )
                    sol_lines.append(
                        f"• <b>№{sq.number} {sub.sub_label}:</b> {_strip_emojis(sub.model_answer)} "
                        f"<i>[{'Дескриптор' if language == 'ru' else 'Дескриптор'}: {_strip_emojis(crit)} — {sub.allocated_marks} {'балл' if language == 'ru' else 'балл'}]</i>"
                    )
        scheme_hdr = (
            "КРИТЕРИИ ОЦЕНИВАНИЯ И ДЕСКРИПТОРЫ"
            if language == "ru"
            else "БАҒАЛАУ КРИТЕРИЙЛЕРІ МЕН ДЕСКРИПТОРЛАР"
        )
        story.append(
            make_callout_block(
                scheme_hdr,
                "<br/>".join(sol_lines),
                bg_hex="#f8fafc",
                accent_hex=palette.dark,
                header_bg_hex=palette.dark,
                base_styles=base_styles,
            )
        )

    # 5. Formula Cheat Sheet (Continuous flow)
    if h_obj.formula_cheat_sheet:
        story.append(Spacer(1, 14))
        story.append(Paragraph(f"<b>{i18n['formula_cheatsheet_title']}</b>", h1_style))
        story.append(
            HRFlowable(width="100%", thickness=1.0, color=colors.HexColor("#cbd5e1"), spaceAfter=10)
        )
        for f in h_obj.formula_cheat_sheet:
            story.append(
                make_formula_callout(
                    title=f.name,
                    latex_code=f.latex,
                    explanation=f.explanation or f.derivation_note,
                    base_styles=base_styles,
                )
            )
            story.append(Spacer(1, 6))

    # 6. Trilingual Glossary (Continuous flow)
    if h_obj.trilingual_glossary:
        story.append(Spacer(1, 14))
        story.append(Paragraph(f"<b>{i18n['glossary_title']}</b>", h1_style))
        story.append(
            HRFlowable(width="100%", thickness=1.0, color=colors.HexColor("#cbd5e1"), spaceAfter=10)
        )
        terms_tuples = [(t.kz, t.ru, t.en) for t in h_obj.trilingual_glossary]
        glossary_table = build_trilingual_glossary_table(terms_tuples)
        story.append(glossary_table)

    canvas_factory = create_canvas_factory(
        subject=subj_str,
        topic=meta.title,
        standard=meta.curriculum_standard or i18n["running_prep_standard"],
        language=language,
    )
    doc.build(story, canvasmaker=canvas_factory)
    buf.seek(0)
    return buf.read()


def export_pdf(notes: dict[str, Any], infographic_png: bytes | None = None) -> bytes:
    """Export study notes to publication-grade PDF with embedded infographics.

    Seamlessly supports both rich SuperHandbookSchema data and legacy notes dictionaries,
    automatically upgrading legacy notes to the publication-grade visual handbook standard!
    """
    if "sections" in notes or "exam_spec_map" in notes or "exam_simulator" in notes:
        return export_super_handbook_pdf(notes, infographic_png)

    # Upgrade flat dictionary into publishing-grade handbook
    title = notes.get("title", "Конспект")
    subject = notes.get("subject", "Общее")
    formulas = notes.get("formulas", [])
    summary = notes.get("summary", "")
    cards = notes.get("cards", [])

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        rightMargin=36,
        leftMargin=36,
        topMargin=40,
        bottomMargin=40,
    )

    base_styles = getSampleStyleSheet()

    h1_style = ParagraphStyle(
        "StudyH1",
        parent=base_styles["Heading1"],
        fontName=_FONT_BOLD,
        fontSize=15,
        leading=19,
        textColor=colors.HexColor("#0f172a"),
        spaceBefore=12,
        spaceAfter=8,
        keepWithNext=True,
    )
    body_style = ParagraphStyle(
        "StudyBody",
        parent=base_styles["Normal"],
        fontName=_FONT_NORMAL,
        fontSize=10,
        leading=14.5,
        textColor=colors.HexColor("#334155"),
        spaceAfter=6,
    )

    story: list[Any] = []

    # 1. Cover Page
    tags = [f"#{w}" for w in re.findall(r"\b[A-Za-zА-Яа-яӘәІіҢңҒғҮүҰұҚқӨөҺһ]{4,}\b", title)[:5]]
    cover_flowables = build_cover_page(
        subject=subject,
        grade="10",
        title=title,
        subtitle="Қорытынды бақылау және тереңдетілген емтиханға арналған оқулық",
        tags=tags,
        cover_image_bytes=infographic_png,
        academic_standard="ҚР Оқу-ағарту министрлігі · ТЖБ / СОЧ / ҰБТ",
        exam_type="ТЖБ (СОЧ)",
    )
    story.extend(cover_flowables)

    # 2. Main Content Section
    story.append(Paragraph(f"<b>{html.escape(_strip_emojis(title).upper())}</b>", h1_style))
    story.append(
        HRFlowable(width="100%", thickness=1.2, color=colors.HexColor("#2563eb"), spaceAfter=12)
    )

    # 3. Formulas (with high-res 300 DPI LaTeX rendering)
    if formulas:
        story.append(Paragraph("<b>КЛЮЧЕВЫЕ ФОРМУЛЫ И ЗАКОНЫ (LATEX 300 DPI)</b>", h1_style))
        for idx, f in enumerate(formulas, start=1):
            story.append(
                make_formula_callout(
                    title=f"Формула {idx}",
                    latex_code=f,
                    explanation="Негізгі есептеу өрнегі",
                    base_styles=base_styles,
                )
            )
            story.append(Spacer(1, 6))
        story.append(Spacer(1, 8))

    # 4. Summary Text (categorized into colored callout blocks)
    if summary:
        story.append(Paragraph("<b>ТЕОРИЯ ЖӘНЕ ПРАКТИКАЛЫҚ ҚОЛДАНУ</b>", h1_style))
        paragraphs = summary.split("\n\n")
        for p in paragraphs:
            clean_p = p.strip()
            if not clean_p:
                continue

            # Detect callout semantic category from emoji or keywords
            if any(k in clean_p for k in ("📌", "Анықтама", "Определение", "Суть темы")):
                story.append(
                    make_callout_block(
                        "АНЫҚТАМА / ОПРЕДЕЛЕНИЕ",
                        clean_p,
                        bg_hex="#f0f7ff",
                        accent_hex="#2563eb",
                        header_bg_hex="#1e40af",
                        base_styles=base_styles,
                    )
                )
                story.append(Spacer(1, 6))
            elif any(k in clean_p for k in ("💡", "Есте сақта", "Запомни", "Правило", "Закон")):
                story.append(
                    make_callout_block(
                        "ЕСТЕ САҚТА! / ЗАПОМНИ!",
                        clean_p,
                        bg_hex="#f5f3ff",
                        accent_hex="#7c3aed",
                        header_bg_hex="#5b21b6",
                        base_styles=base_styles,
                    )
                )
                story.append(Spacer(1, 6))
            elif any(
                k in clean_p
                for k in ("⚠️", "Жиі қате", "Подводные камни", "Частые ошибки", "Қателік")
            ):
                story.append(
                    make_callout_block(
                        "ЖИІ ҚАТЕ / ЧАСТАЯ ОШИБКА",
                        clean_p,
                        bg_hex="#fef2f2",
                        accent_hex="#dc2626",
                        header_bg_hex="#991b1b",
                        base_styles=base_styles,
                    )
                )
                story.append(Spacer(1, 6))
            elif any(k in clean_p for k in ("✍️", "Пример", "Мысал", "Шешуі", "Задача")):
                story.append(
                    make_callout_block(
                        "ТИПТІК ЕСЕП ШЕШУІ МЕН БАЛЛ ҚОЮ [КРИТЕРИЙЛЕР]",
                        clean_p,
                        bg_hex="#f0fdf4",
                        accent_hex="#16a34a",
                        header_bg_hex="#15803d",
                        base_styles=base_styles,
                    )
                )
                story.append(Spacer(1, 6))
            else:
                story.append(Paragraph(clean_markup_to_reportlab_xml(clean_p), body_style))

    # 5. Flashcards / Self-Check Quiz
    if cards:
        story.append(Spacer(1, 8))
        story.append(Paragraph("<b>ӨЗІҢДІ ТЕКСЕР / САМОПРОВЕРКА</b>", h1_style))
        quiz_lines = []
        for i, card in enumerate(cards, start=1):
            q_text = card.get("q", "")
            a_text = card.get("a", "")
            quiz_lines.append(
                f"<b>{i}. {html.escape(_strip_emojis(q_text))}</b><br/>"
                f"<i>Дұрыс жауабы: {html.escape(_strip_emojis(a_text))}</i>"
            )
            quiz_lines.append("")

        story.append(
            make_quiz_callout(
                header_title="ТЕСТ ЖӘНЕ САМОПРОВЕРКА",
                question_and_options_html="<br/>".join(quiz_lines),
                base_styles=base_styles,
            )
        )

    canvas_factory = create_canvas_factory(
        subject=subject,
        topic=title,
        standard="ТЖБ / СОЧ / ҰБТ",
    )
    doc.build(story, canvasmaker=canvas_factory)
    buf.seek(0)
    return buf.read()


def _add_formatted_docx_paragraph(doc: Any, raw_text: str) -> None:
    """Renders markdown headings, bold/code inline spans, and bullets cleanly in Word."""
    for raw_line in raw_text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        m_head = re.match(r"^#{1,4}\s+(.+?)\s*$", line)
        if m_head:
            doc.add_heading(m_head.group(1).strip("* ").strip(), level=3)
            continue
        if re.match(r"^[-*]\s+", line):
            line = "• " + re.sub(r"^[-*]\s+", "", line, count=1)

        p = doc.add_paragraph()
        tokens = re.split(r"(\*\*[^*\n]+\*\*|`[^`\n]+`)", line)
        for tok in tokens:
            if not tok:
                continue
            if tok.startswith("**") and tok.endswith("**") and len(tok) > 4:
                r = p.add_run(tok[2:-2])
                r.bold = True
            elif tok.startswith("`") and tok.endswith("`") and len(tok) > 2:
                r = p.add_run(tok[1:-1])
                r.font.name = "Consolas"
                r.font.color.rgb = RGBColor(0x1E, 0x3A, 0x8A)
            else:
                p.add_run(tok)


def export_docx(notes: dict[str, Any], infographic_png: bytes | None = None) -> bytes:
    """Export study notes to Microsoft Word (.docx) document with verified visuals, videos, and sources."""
    doc = docx.Document()

    # Style definitions
    normal_style = doc.styles["Normal"]
    normal_font = normal_style.font
    normal_font.name = "Calibri"
    normal_font.size = Pt(11)
    normal_font.color.rgb = RGBColor(0x33, 0x41, 0x55)

    # Document Header
    subject_p = doc.add_paragraph()
    subj_run = subject_p.add_run(f"ПРЕДМЕТ: {notes.get('subject', 'Учебная дисциплина').upper()}")
    subj_run.bold = True
    subj_run.font.size = Pt(10)
    subj_run.font.color.rgb = RGBColor(0x3B, 0x82, 0xF6)

    title_p = doc.add_heading(level=1)
    title_run = title_p.add_run(notes.get("title", "Конспект"))
    title_run.font.name = "Calibri"
    title_run.font.size = Pt(20)
    title_run.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)

    # Embedded verified visuals (user uploads + web media) and/or infographic
    placed_hashes: set[str] = set()
    visual_items = list(notes.get("visuals") or [])
    if not visual_items and notes.get("web_image_bytes"):
        visual_items.append(
            {
                "png_bytes": notes["web_image_bytes"],
                "caption": notes.get("web_image_caption") or "Верифицированная научная иллюстрация",
            }
        )
    if infographic_png:
        visual_items.append({"png_bytes": infographic_png, "caption": "Учебная схема Knowly"})

    for vis in visual_items[:3]:
        raw_img = vis.get("png_bytes") if isinstance(vis, dict) else None
        if not raw_img:
            continue
        import hashlib as _hs

        digest = _hs.md5(raw_img).hexdigest()
        if digest in placed_hashes:
            continue
        placed_hashes.add(digest)
        try:
            doc.add_picture(io.BytesIO(raw_img), width=Inches(6.0))
            cap_txt = str((vis.get("caption") or vis.get("attribution") or "")).strip()
            if cap_txt:
                cap_p = doc.add_paragraph()
                cap_r = cap_p.add_run(f"Рисунок: {cap_txt}")
                cap_r.italic = True
                cap_r.font.size = Pt(9.5)
                cap_r.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)
        except Exception:
            pass

    # Formulas
    formulas = notes.get("formulas", [])
    if formulas:
        doc.add_heading("Ключевые формулы и законы", level=2)
        table = doc.add_table(rows=0, cols=1)
        table.style = "Table Grid"
        for f in formulas:
            row_cells = table.add_row().cells
            p = row_cells[0].paragraphs[0]
            p.paragraph_format.left_indent = Inches(0.15)
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(4)
            run = p.add_run(f"◆  {f}")
            run.bold = True
            run.font.name = "Consolas"
            run.font.size = Pt(11)
            run.font.color.rgb = RGBColor(0x1E, 0x3A, 0x8A)
        doc.add_paragraph()

    # Summary
    summary = notes.get("summary", "")
    if summary:
        doc.add_heading("Теоретический конспект и примеры", level=2)
        paragraphs = summary.split("\n\n")
        for p_text in paragraphs:
            clean = p_text.strip()
            if not clean:
                continue
            _add_formatted_docx_paragraph(doc, clean)

    # Flashcards
    cards = notes.get("cards", [])
    if cards:
        doc.add_heading("Карточки для самопроверки", level=2)
        card_table = doc.add_table(rows=0, cols=2)
        card_table.style = "Table Grid"
        hdr_cells = card_table.add_row().cells
        hdr_cells[0].paragraphs[0].add_run("Вопрос").bold = True
        hdr_cells[1].paragraphs[0].add_run("Ответ").bold = True

        for card in cards:
            row = card_table.add_row().cells
            row[0].paragraphs[0].add_run(card.get("q", ""))
            row[1].paragraphs[0].add_run(card.get("a", ""))

    # Video resources & web sources
    videos = notes.get("videos") or []
    if videos:
        doc.add_heading("Рекомендуемые видеоуроки", level=2)
        for v in videos[:4]:
            vp = doc.add_paragraph()
            vr = vp.add_run(f"• {v.get('title', 'Видеоурок')}")
            vr.bold = True
            chan = v.get("channel") or "YouTube"
            dur = v.get("duration") or v.get("duration_text") or ""
            url = v.get("url") or ""
            vp.add_run(f" — {chan}{f' ({dur})' if dur else ''}")
            if url:
                vp.add_run(f"\n  {url}").font.color.rgb = RGBColor(0x25, 0x63, 0xEB)

    web_sources = notes.get("web_sources") or []
    if web_sources:
        doc.add_heading("Проверенные источники", level=2)
        for idx, src in enumerate(web_sources[:5], 1):
            sp = doc.add_paragraph()
            sp.add_run(f"[{idx}] {src.get('title', 'Источник')} ")
            if src.get("domain"):
                sp.add_run(f"({src['domain']}) ")
            if src.get("url"):
                ur = sp.add_run(f"— {src['url']}")
                ur.font.color.rgb = RGBColor(0x25, 0x63, 0xEB)

    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf.read()


def export_html(notes: dict[str, Any], infographic_svg: str | None = None) -> str:
    """Export study notes to responsive, printable HTML5 document with visuals, videos, and sources."""
    import base64 as _b64

    title = html.escape(notes.get("title", "Конспект"))
    subject = html.escape(notes.get("subject", "Учебная дисциплина"))
    formulas = notes.get("formulas", [])
    summary = notes.get("summary", "")
    cards = notes.get("cards", [])

    # Format formulas
    formula_items = "".join(
        f'<div class="formula-badge"><code>{html.escape(f)}</code>'
        f'<button class="copy-btn" title="Копировать" onclick="navigator.clipboard.writeText(this.previousElementSibling.innerText); this.innerText=\'✓\'; setTimeout(()=>this.innerText=\'📋\', 1500)">📋</button></div>'
        for f in formulas
    )
    formulas_section = (
        f'<h2>Ключевые формулы и законы</h2><div class="formulas-wrap">{formula_items}</div>'
        if formulas
        else ""
    )

    # Format summary (convert markdown headings, bullets, bold, and inline code)
    paragraphs = summary.split("\n\n")
    summary_html_parts = []
    for p in paragraphs:
        clean = p.strip()
        if not clean:
            continue
        m_head = re.match(r"^#{1,4}\s+(.+?)\s*$", clean)
        if m_head:
            summary_html_parts.append(
                f"<h3>{html.escape(m_head.group(1).strip('* ').strip())}</h3>"
            )
            continue
        escaped = html.escape(clean)
        escaped = re.sub(r"^[ \t]*[-*]\s+", "• ", escaped, flags=re.MULTILINE)
        escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
        escaped = re.sub(r"`(.+?)`", r"<code>\1</code>", escaped)
        escaped = escaped.replace("\n", "<br/>")
        summary_html_parts.append(f"<p>{escaped}</p>")
    summary_html = "".join(summary_html_parts)

    # Format cards (interactive details accordion)
    cards_html_parts = []
    for i, c in enumerate(cards, start=1):
        q = html.escape(c.get("q", ""))
        a = html.escape(c.get("a", ""))
        cards_html_parts.append(
            f"""
            <details class="card-item" open>
              <summary class="card-q"><strong>#{i}:</strong> {q}</summary>
              <div class="card-a">{a}</div>
            </details>
            """
        )
    cards_html = "".join(cards_html_parts)

    # Verified raster visuals + fallback SVG
    visual_figs: list[str] = []
    visual_items = list(notes.get("visuals") or [])
    if not visual_items and notes.get("web_image_bytes"):
        visual_items.append(
            {
                "png_bytes": notes["web_image_bytes"],
                "caption": notes.get("web_image_caption") or "Верифицированная иллюстрация",
            }
        )
    for vis in visual_items[:2]:
        raw_img = vis.get("png_bytes") if isinstance(vis, dict) else None
        if raw_img:
            img_b64 = _b64.b64encode(raw_img).decode("ascii")
            cap = html.escape(str(vis.get("caption") or vis.get("attribution") or ""))
            cap_html = (
                f'<figcaption style="font-size:13px;color:var(--muted);margin-top:6px">{cap}</figcaption>'
                if cap
                else ""
            )
            visual_figs.append(
                f'<figure class="infographic-container"><img src="data:image/png;base64,{img_b64}" '
                f'style="max-width:100%;max-height:420px;border-radius:10px;border:1px solid var(--border)" alt="{title}"/>{cap_html}</figure>'
            )
    if infographic_svg and not visual_figs:
        visual_figs.append(f'<div class="infographic-container">{infographic_svg}</div>')
    svg_section = "\n".join(visual_figs)

    videos_section = ""
    if notes.get("videos"):
        v_parts: list[str] = []
        for v in (notes.get("videos") or [])[:4]:
            v_url = html.escape(str(v.get("url") or "#"), quote=True)
            v_title = html.escape(str(v.get("title") or "Видеоурок"))
            v_chan = html.escape(str(v.get("channel") or "YouTube"))
            v_dur_raw = str(v.get("duration") or v.get("duration_text") or "").strip()
            v_dur = f", {html.escape(v_dur_raw)}" if v_dur_raw else ""
            v_parts.append(
                f'<div class="card-item"><a href="{v_url}" target="_blank" rel="noopener" '
                f'style="color:var(--accent);font-weight:600;text-decoration:none">🎬 {v_title}</a> '
                f'<span style="color:var(--muted);font-size:13px">({v_chan}{v_dur})</span></div>'
            )
        videos_section = f"<h2>Рекомендуемые видеоуроки</h2><div>{''.join(v_parts)}</div>"

    sources_section = ""
    if notes.get("web_sources"):
        s_items = "".join(
            f'<li><a href="{html.escape(str(s.get("url") or "#"), quote=True)}" target="_blank" rel="noopener" style="color:var(--accent)">{html.escape(str(s.get("title") or "Источник"))}</a> '
            f'<span style="color:var(--muted);font-size:13px">— {html.escape(str(s.get("domain") or ""))}</span></li>'
            for s in (notes.get("web_sources") or [])[:5]
        )
        sources_section = f"<h2>Проверенные источники</h2><ul>{s_items}</ul>"

    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <title>{title} — Knowly</title>
  <style>
    :root {{
      --bg: #0b0f19;
      --surface: #131926;
      --card-bg: #1a2234;
      --accent: #38bdf8;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --border: #243048;
    }}
    body.light-theme {{
      --bg: #f8fafc;
      --surface: #ffffff;
      --card-bg: #f1f5f9;
      --accent: #0284c7;
      --text: #0f172a;
      --muted: #64748b;
      --border: #e2e8f0;
    }}
    @media (prefers-color-scheme: light) {{
      :root {{
        --bg: #f8fafc;
        --surface: #ffffff;
        --card-bg: #f1f5f9;
        --accent: #0284c7;
        --text: #0f172a;
        --muted: #64748b;
        --border: #e2e8f0;
      }}
    }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.6;
      padding: 24px;
      margin: 0;
      transition: background 0.2s, color 0.2s;
    }}
    .container {{
      max-width: 860px;
      margin: 0 auto;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 32px;
      box-shadow: 0 10px 30px rgba(0,0,0,0.15);
    }}
    .action-bar {{
      display: flex;
      justify-content: flex-end;
      gap: 10px;
      margin-bottom: 16px;
    }}
    .action-btn {{
      background: var(--card-bg);
      border: 1px solid var(--border);
      color: var(--text);
      padding: 6px 12px;
      border-radius: 8px;
      font-size: 13px;
      cursor: pointer;
      font-weight: 600;
      transition: background 0.15s, border-color 0.15s;
    }}
    .action-btn:hover {{
      border-color: var(--accent);
      color: var(--accent);
    }}
    .subject-tag {{
      display: inline-block;
      padding: 4px 10px;
      border-radius: 6px;
      font-size: 12px;
      font-weight: 700;
      text-transform: uppercase;
      background: rgba(56, 189, 248, 0.15);
      color: var(--accent);
      margin-bottom: 8px;
    }}
    h1 {{
      margin: 0 0 16px 0;
      font-size: 26px;
      letter-spacing: -0.02em;
    }}
    h2 {{
      margin: 28px 0 12px 0;
      font-size: 18px;
      border-bottom: 1px solid var(--border);
      padding-bottom: 6px;
    }}
    .formula-badge {{
      display: inline-flex;
      align-items: center;
      gap: 8px;
      background: var(--card-bg);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 8px 14px;
      margin: 4px 6px 4px 0;
      font-size: 14px;
    }}
    .copy-btn {{
      background: transparent;
      border: none;
      cursor: pointer;
      font-size: 12px;
      color: var(--muted);
      padding: 2px 4px;
      border-radius: 4px;
    }}
    .copy-btn:hover {{
      color: var(--accent);
      background: rgba(56, 189, 248, 0.1);
    }}
    .infographic-container {{
      margin: 20px 0;
      text-align: center;
    }}
    .card-item {{
      background: var(--card-bg);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 12px 16px;
      margin-bottom: 10px;
      cursor: pointer;
    }}
    .card-q {{
      color: var(--accent);
      font-weight: 600;
      margin-bottom: 4px;
      user-select: none;
    }}
    .card-a {{
      color: var(--text);
      font-size: 14px;
      margin-top: 8px;
      padding-top: 8px;
      border-top: 1px dashed var(--border);
    }}
    @media print {{
      body {{ background: #fff; color: #000; padding: 0; }}
      .container {{ box-shadow: none; border: none; padding: 0; }}
      .action-bar, .copy-btn {{ display: none !important; }}
    }}
  </style>
</head>
<body>
  <div class="container">
    <div class="action-bar">
      <button class="action-btn" onclick="document.body.classList.toggle('light-theme')">🌓 Тема</button>
      <button class="action-btn" onclick="window.print()">🖨 Печать / PDF</button>
    </div>
    <div class="subject-tag">{subject}</div>
    <h1>{title}</h1>
    {svg_section}
    {formulas_section}
    <h2>Теоретический конспект</h2>
    <div class="summary-wrap">{summary_html}</div>
    <h2>Карточки для самопроверки</h2>
    <div class="cards-wrap">{cards_html}</div>
    {videos_section}
    {sources_section}
  </div>
</body>
</html>
"""


def export_pptx(notes: dict[str, Any], infographic_png: bytes | None = None) -> bytes:
    """Export study notes to publication-quality 16:9 widescreen PowerPoint presentation."""
    from app.presentation_generator import generate_presentation

    return generate_presentation(notes, infographic_png=infographic_png)


def export_xlsx(notes: dict[str, Any]) -> bytes:
    """Export study notes to publication-quality Excel calculation spreadsheet."""
    from app.sheets_generator import export_xlsx as _export_xlsx

    return _export_xlsx(notes)
