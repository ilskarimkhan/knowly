"""Multi-format document exporters: PDF, DOCX, and HTML."""

import html
import io
import os
import re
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


def _strip_emojis(text: str) -> str:
    """Replaces or strips supplementary-plane colour emojis into clean typographic text."""
    if not text:
        return ""
    cleaned = _EMOJI_PATTERN.sub("", text)
    cleaned = re.sub(r" {2,}", " ", cleaned)
    return cleaned.strip()


def clean_markup_to_reportlab_xml(text: str) -> str:
    """Safely converts Markdown, HTML and exam points to valid ReportLab Paragraph XML.

    - Strips emojis completely (Zero-Tofu).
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
        header_left = truncate_str_to_width(
            f"{subj_clean} · {topic_clean}", _FONT_BOLD, 8.5, max_left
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
        self.drawString(left_m, 22, "Knowly AI · Образовательный стандарт")

        page_str = f"Стр. {self._pageNumber} из {total_pages}"
        self.setFont(_FONT_BOLD, 8.5)
        self.drawRightString(right_m, 22, page_str)

        self.restoreState()


# Backwards compatibility alias
NumberedCanvas = EducationalNumberedCanvas


def create_canvas_factory(
    subject: str = "Knowly AI",
    topic: str = "Учебное пособие",
    standard: str = "ТЖБ / СОЧ / ҰБТ",
):
    """Creates a bound canvasmaker class with document metadata for SimpleDocTemplate."""

    class BoundCanvas(EducationalNumberedCanvas):
        pass

    BoundCanvas.doc_subject = subject
    BoundCanvas.doc_topic = topic
    BoundCanvas.doc_standard = standard
    return BoundCanvas


def formula_bytes_to_flowable(
    png_bytes: bytes | None,
    max_width: float = 480.0,
    max_height: float = 75.0,
    dpi: float = 300.0,
    h_align: str = "CENTER",
    scale_boost: float = 1.15,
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
    """Universal factory for LaTeX tcolorbox-style colored callout blocks.

    - Row 0: Solid colored header band with bold white uppercase title (Zero-Tofu).
    - Rows 1..N: Tinted body rows with left accent border (3.5pt).
    - Splits cleanly across page breaks if needed.
    """
    styles = base_styles or getSampleStyleSheet()
    clean_hdr = _strip_emojis(header_title).strip()
    clean_hdr = re.sub(r"</?[a-z0-9]+[^>]*>", "", clean_hdr, flags=re.IGNORECASE).strip().upper()

    hdr_bar_bg = header_bg_hex or accent_hex
    hdr_style = ParagraphStyle(
        f"TColorHdr_{accent_hex.strip('#')}",
        parent=styles["Heading3"],
        fontName=_FONT_BOLD,
        fontSize=9.0,
        leading=12.5,
        textColor=colors.white,
    )
    p_hdr = Paragraph(f"<b>{html.escape(clean_hdr)}</b>", hdr_style)

    body_style = ParagraphStyle(
        f"TColorBody_{accent_hex.strip('#')}",
        parent=styles["Normal"],
        fontName=_FONT_NORMAL,
        fontSize=9.5,
        leading=14.0,
        textColor=colors.HexColor("#1e293b"),
    )

    rows: list[list[Any]] = [[[p_hdr]]]

    if isinstance(body_content, str):
        paras = body_content.strip().split("\n\n")
        for p in paras:
            cp = p.strip()
            if cp:
                rows.append([[Paragraph(clean_markup_to_reportlab_xml(cp), body_style)]])
    elif isinstance(body_content, list):
        for item in body_content:
            if isinstance(item, str):
                rows.append([[Paragraph(clean_markup_to_reportlab_xml(item), body_style)]])
            else:
                rows.append([[item]])

    tbl = Table(rows, colWidths=[width])
    tbl.setStyle(
        TableStyle(
            [
                # Header Bar
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(hdr_bar_bg)),
                ("TOPPADDING", (0, 0), (-1, 0), 4),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 4),
                ("LEFTPADDING", (0, 0), (-1, 0), 10),
                ("RIGHTPADDING", (0, 0), (-1, 0), 10),
                # Body Rows
                ("BACKGROUND", (0, 1), (-1, -1), colors.HexColor(bg_hex)),
                ("LINEBEFORE", (0, 1), (0, -1), 3.5, colors.HexColor(accent_hex)),
                ("BOX", (0, 0), (-1, -1), 1.0, colors.HexColor(accent_hex)),
                ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
                ("TOPPADDING", (0, 1), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 1), (-1, -1), 6),
                ("LEFTPADDING", (0, 1), (-1, -1), 10),
                ("RIGHTPADDING", (0, 1), (-1, -1), 10),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    return tbl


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
        fontSize=10.5,
        leading=14,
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
    cell_items: list[Any] = [Paragraph(f"<b>{html.escape(clean_t)}</b>", t_style), Spacer(1, 4)]

    # Attempt high-res 300 DPI LaTeX rendering at generous 24pt base size
    latex_png = render_latex_formula(latex_code, color="#1e3a8a", fontsize=24, dpi=300)
    formula_img = formula_bytes_to_flowable(
        latex_png, max_width=INNER_CALLOUT_WIDTH, max_height=75.0
    )

    if formula_img:
        cell_items.append(formula_img)
    else:
        # High-contrast readable fallback
        code_s = ParagraphStyle(
            "FCode",
            parent=styles["Normal"],
            fontName=_FONT_BOLD,
            fontSize=11.5,
            leading=16,
            textColor=colors.HexColor("#1e3a8a"),
        )
        cell_items.append(Paragraph(f"<code>{html.escape(latex_code)}</code>", code_s))

    if explanation:
        cell_items.append(Spacer(1, 3))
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
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f0f7ff")),
                ("LINEBEFORE", (0, 0), (0, -1), 3.5, colors.HexColor("#2563eb")),
                ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#93c5fd")),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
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
    caption: str = "Ғылыми схема және құбылыс моделі",
    source: str = "Wikimedia Commons / Academic Open Archive",
    width: float = USABLE_WIDTH,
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

        content = [
            img_flowable,
            Spacer(1, 4),
            Paragraph(f"<b>Сурет 1:</b> {html.escape(_strip_emojis(caption))}", caption_s),
            Paragraph(f"<i>Дереккөз: {html.escape(_strip_emojis(source))}</i>", src_s),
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
) -> list[Any]:
    """Renders a publishing-grade textbook cover page with hero banner and metadata, ending in PageBreak."""
    story: list[Any] = []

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
    clean_grade = (
        f"{_strip_emojis(str(grade))}-СЫНЫП"
        if str(grade).isdigit()
        else _strip_emojis(str(grade)).upper()
    )
    badge_text = f"{clean_subj} · {clean_grade} · {exam_type.upper()} ДАЙЫНДЫҚ ОҚУЛЫҒЫ"

    tag_str = (
        "  ".join([f"#{t.strip('# ')}" for t in tags[:6]]) if tags else "#Оқулық #Дайындық #Емтихан"
    )

    hero_cell_flowables = [
        Paragraph(html.escape(badge_text), badge_style),
        Paragraph(html.escape(_strip_emojis(title)), title_style),
        Paragraph(html.escape(_strip_emojis(subtitle)), sub_style),
        Paragraph(html.escape(tag_str), tag_style),
    ]

    hero_table = Table([[hero_cell_flowables]], colWidths=[USABLE_WIDTH])
    hero_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#0f172a")),
                ("LEFTPADDING", (0, 0), (-1, -1), 18),
                ("RIGHTPADDING", (0, 0), (-1, -1), 18),
                ("TOPPADDING", (0, 0), (-1, -1), 20),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 20),
            ]
        )
    )
    story.append(hero_table)
    story.append(Spacer(1, 14))

    # Hero illustration / chart (if provided)
    if cover_image_bytes:
        cover_img = formula_bytes_to_flowable(
            cover_image_bytes,
            max_width=USABLE_WIDTH,
            max_height=220.0,
            dpi=300.0,
        )
        if cover_img:
            story.append(cover_img)
            story.append(Spacer(1, 14))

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
            Paragraph("<b>Құрастырушы:</b> Knowly AI Education Engine", meta_style),
            Paragraph(f"<b>Оқу стандарты:</b> {html.escape(academic_standard)}", meta_style),
        ],
        [
            Paragraph("<b>Академиялық деңгей:</b> А-деңгей (Тереңдетілген)", meta_style),
            Paragraph("<b>Құжат түрі:</b> Ресми оқу-әдістемелік суперконспект", meta_style),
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
        academic_standard=meta.curriculum_standard,
        exam_type=meta.exam_type,
    )
    story.extend(cover_flowables)

    # 2. Executive Navigation (TOC) & "Қалай оқу керек / How to study"
    story.append(Paragraph("<b>МАЗМҰНЫ ЖӘНЕ ОҚУ ӘДІСТЕМЕСІ</b>", h1_style))
    story.append(
        HRFlowable(width="100%", thickness=1.0, color=colors.HexColor("#cbd5e1"), spaceAfter=10)
    )

    # Study Tips Callout
    tips_text = (
        "<b>ҚАЛАЙ ОҚУ КЕРЕК:</b> Әр бөлім: оқу мақсаты → анықтама мен физикалық мағынасы → "
        "формула (қорытылуымен) → шешілген мысалдар (ТЖБ форматында, балл қою критерийлерімен) → "
        "есте сақта / жиі қате → өзіңді тексер.<br/>"
        "Соңында — спецификация бойынша толық ТЖБ бақылау нұсқасы, формулалар шпаргалкасы және үш тілді сөздік."
    )
    if h_obj.study_guide_tips:
        custom_tips = "<br/>• ".join([_strip_emojis(t) for t in h_obj.study_guide_tips])
        tips_text += f"<br/><br/><b>Нақты нұсқаулықтар:</b><br/>• {custom_tips}"

    story.append(
        make_callout_block(
            "ӘДІСТЕМЕЛІК НҰСҚАУЛЫҚ (HOW TO STUDY)",
            tips_text,
            bg_hex="#f8fafc",
            accent_hex="#475569",
            header_bg_hex="#334155",
            base_styles=base_styles,
        )
    )
    story.append(Spacer(1, 10))

    # Exam Specification Map Table
    if h_obj.exam_spec_map:
        story.append(Paragraph("<b>ТЖБ / СОЧ СПЕЦИФИКАЦИЯ КАРТАСЫ</b>", h2_style))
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
            textColor=colors.HexColor("#2563eb"),
        )

        spec_data = [
            [
                Paragraph("<b>Мақсат коды</b>", spec_hdr_s),
                Paragraph("<b>Тексерілетін білім мен дағды</b>", spec_hdr_s),
                Paragraph("<b>Ойлау деңгейі</b>", spec_hdr_s),
                Paragraph("<b>Тапсырма</b>", spec_hdr_s),
                Paragraph("<b>Балл</b>", spec_hdr_s),
            ]
        ]
        for spec in h_obj.exam_spec_map:
            spec_data.append(
                [
                    Paragraph(html.escape(_strip_emojis(spec.objective_code)), spec_code_s),
                    Paragraph(
                        html.escape(_strip_emojis(spec.description_kz or spec.description_ru)),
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
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
                    (
                        "ROWBACKGROUNDS",
                        (0, 1),
                        (-1, -1),
                        [colors.white, colors.HexColor("#f8fafc")],
                    ),
                    ("LINEABOVE", (0, 0), (-1, 0), 1.2, colors.HexColor("#0f172a")),
                    ("LINEBELOW", (0, 0), (-1, 0), 1.0, colors.HexColor("#1e293b")),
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
            story.append(Spacer(1, 14))
        sec_header = f"БӨЛІМ {sec.section_number}: {_strip_emojis(sec.title).upper()} · [{_strip_emojis(sec.objective_code)}]"
        story.append(Paragraph(f"<b>{html.escape(sec_header)}</b>", h1_style))
        story.append(
            HRFlowable(width="100%", thickness=1.2, color=colors.HexColor("#2563eb"), spaceAfter=10)
        )

        # 3.1. Definitions (Blue Callout)
        if sec.definitions:
            def_text_parts = []
            for d in sec.definitions:
                t = _strip_emojis(d.get("term", ""))
                df = _strip_emojis(d.get("definition", ""))
                def_text_parts.append(f"• <b>{t}:</b> {df}")
            def_content = "<br/>".join(def_text_parts)
            story.append(
                make_callout_block(
                    "АНЫҚТАМА ЖӘНЕ ФИЗИКАЛЫҚ МАҒЫНАСЫ",
                    def_content,
                    bg_hex="#f0f7ff",
                    accent_hex="#2563eb",
                    header_bg_hex="#1e40af",
                    base_styles=base_styles,
                )
            )
            story.append(Spacer(1, 10))

        # 3.2. Theoretical text
        if sec.theory_text_md:
            for p in sec.theory_text_md.split("\n\n"):
                clean_p = p.strip()
                if clean_p:
                    story.append(Paragraph(clean_markup_to_reportlab_xml(clean_p), body_style))

            if i == 1 and theory_image_bytes:
                fig_caption = (
                    theory_image_caption or f"{sec.title} — ғылыми сұлбасы мен құбылыс моделі"
                )
                fig_block = build_scientific_figure_block(
                    theory_image_bytes,
                    caption=fig_caption,
                )
                if fig_block:
                    story.append(Spacer(1, 6))
                    story.append(fig_block)
                    story.append(Spacer(1, 8))

        # 3.3. Formulas Block
        if sec.formulas:
            story.append(Spacer(1, 6))
            for f in sec.formulas:
                var_str = ""
                if f.variables:
                    var_str = "<b>Шамалар мен бірліктер:</b> " + "; ".join(
                        [f"<code>{v.symbol}</code> — {v.name_kz} ({v.unit})" for v in f.variables]
                    )
                story.append(
                    make_formula_callout(
                        title=f"Формула: {_strip_emojis(f.name)}",
                        latex_code=f.latex,
                        explanation=f.explanation or f.derivation_note,
                        variables_info=var_str,
                        base_styles=base_styles,
                    )
                )
                story.append(Spacer(1, 8))

        # 3.4. Key Laws and Rules (Purple Callout)
        if sec.key_laws_and_rules:
            rule_text = "<br/>".join([f"• {_strip_emojis(r)}" for r in sec.key_laws_and_rules])
            story.append(
                make_callout_block(
                    "ЕСТЕ САҚТА! / НЕГІЗГІ ҚАҒИДА",
                    rule_text,
                    bg_hex="#f5f3ff",
                    accent_hex="#7c3aed",
                    header_bg_hex="#5b21b6",
                    base_styles=base_styles,
                )
            )
            story.append(Spacer(1, 10))

        # 3.5. Pitfalls and Common Mistakes (Red Callout)
        if sec.pitfalls_and_traps:
            pit_text = "<br/>".join([f"• {_strip_emojis(p)}" for p in sec.pitfalls_and_traps])
            story.append(
                make_callout_block(
                    "ЖИІ ҚАТЕ / ЕМТИХАНДАҒЫ ТҰЗАҚТАР",
                    pit_text,
                    bg_hex="#fef2f2",
                    accent_hex="#dc2626",
                    header_bg_hex="#991b1b",
                    base_styles=base_styles,
                )
            )
            story.append(Spacer(1, 10))

        # 3.6. Worked Examples with Marks (Green Callout)
        if sec.worked_examples:
            for ex in sec.worked_examples:
                steps_html = [f"<b>Тапсырма:</b> {_strip_emojis(ex.problem_statement)}<br/>"]
                for st in ex.solution_steps:
                    steps_html.append(
                        f"<b>[Қадам {st.step_number}]:</b> {_strip_emojis(st.description)} "
                        f"<i>({_strip_emojis(st.grading_descriptor)})</i> "
                        f"[{st.allocated_marks} балл]"
                    )
                steps_html.append(f"<br/><b>Жауабы:</b> <b>{_strip_emojis(ex.final_answer)}</b>")
                if ex.pitfall_warning:
                    steps_html.append(f"<br/><i>Ескерту: {_strip_emojis(ex.pitfall_warning)}</i>")

                story.append(
                    make_callout_block(
                        f"ТИПТІК ЕСЕП: {_strip_emojis(ex.title)} [{ex.total_marks} БАЛЛ]",
                        "<br/>".join(steps_html),
                        bg_hex="#f0fdf4",
                        accent_hex="#16a34a",
                        header_bg_hex="#15803d",
                        base_styles=base_styles,
                    )
                )
                story.append(Spacer(1, 10))

        # 3.7. Self Check Quiz
        if sec.self_check_questions:
            q_parts = []
            for q_idx, sc in enumerate(sec.self_check_questions, start=1):
                q_parts.append(
                    f"<b>{q_idx}. {_strip_emojis(sc.question)}</b><br/>"
                    f"<i>Жауабы: {_strip_emojis(sc.correct_answer)}</i>"
                )
                if sc.hint:
                    q_parts.append(f"<i>Нұсқау: {_strip_emojis(sc.hint)}</i>")
                q_parts.append("")
            story.append(
                make_quiz_callout(
                    f"ӨЗІҢДІ ТЕКСЕР (БӨЛІМ {sec.section_number})",
                    "<br/>".join(q_parts),
                    base_styles=base_styles,
                )
            )
            story.append(Spacer(1, 10))

    # 4. Exam Simulator (ТЖБ / СОЧ Тренажер)
    if h_obj.exam_simulator:
        sim = h_obj.exam_simulator
        story.append(Spacer(1, 14))
        story.append(
            Paragraph(f"<b>{html.escape(_strip_emojis(sim.exam_title).upper())}</b>", h1_style)
        )
        story.append(
            Paragraph(
                f"<b>Уақыты:</b> {sim.duration_minutes} минут · <b>Максималды балл:</b> {sim.total_marks} · <b>Өту балы:</b> {sim.passing_score}",
                body_style,
            )
        )
        story.append(
            HRFlowable(width="100%", thickness=1.2, color=colors.HexColor("#0f172a"), spaceAfter=12)
        )

        # Section A: MCQ
        if sim.section_a_mcq:
            story.append(
                Paragraph(
                    "<b>СЕКЦИЯ А: Тест тапсырмалары (бір дұрыс жауапты таңдаңыз)</b>", h2_style
                )
            )
            for mc in sim.section_a_mcq:
                opts = "   ".join(
                    [f"<b>{k})</b> {html.escape(_strip_emojis(v))}" for k, v in mc.options.items()]
                )
                mc_text = (
                    f"<b>№{mc.number}. [{mc.objective_code}]</b> {_strip_emojis(mc.text)} "
                    f"[{mc.mark if hasattr(mc, 'mark') else 1} балл]<br/>{opts}"
                )
                story.append(Paragraph(clean_markup_to_reportlab_xml(mc_text), body_style))
                story.append(Spacer(1, 4))

        # Section B: Structured Questions
        if sim.section_b_structured:
            story.append(Spacer(1, 8))
            story.append(
                Paragraph(
                    "<b>СЕКЦИЯ В: Құрылымдалған есептер (шешу жолын толық жазыңыз)</b>", h2_style
                )
            )
            for sq in sim.section_b_structured:
                story.append(
                    Paragraph(
                        clean_markup_to_reportlab_xml(
                            f"<b>№{sq.number}. [{sq.objective_code}]</b> {_strip_emojis(sq.context_text)} "
                            f"[{sq.total_marks} балл]"
                        ),
                        body_style,
                    )
                )
                for sub in sq.sub_questions:
                    story.append(
                        Paragraph(
                            clean_markup_to_reportlab_xml(
                                f"&nbsp;&nbsp;&nbsp;&nbsp;<b>{html.escape(_strip_emojis(sub.sub_label))}</b> {html.escape(_strip_emojis(sub.text))} "
                                f"[{sub.allocated_marks} балл]"
                            ),
                            body_style,
                        )
                    )
                    story.append(Spacer(1, 2))
                story.append(Spacer(1, 6))

        # Full Solutions & Mark Scheme
        story.append(Spacer(1, 10))
        story.append(Paragraph("<b>ШЕШУЛЕРІ ЖӘНЕ БАЛЛ ҚОЮ КЕСТЕСІ (MARK SCHEME)</b>", h2_style))
        sol_lines = []
        if sim.section_a_mcq:
            mc_keys = ", ".join(
                [f"<b>№{m.number}:</b> {m.correct_option}" for m in sim.section_a_mcq]
            )
            sol_lines.append(f"<b>Секция А жауаптары:</b> {mc_keys}<br/>")
        if sim.section_b_structured:
            for sq in sim.section_b_structured:
                for sub in sq.sub_questions:
                    crit = "; ".join(sub.criteria) if sub.criteria else "Дұрыс шешім мен есептеу"
                    sol_lines.append(
                        f"• <b>№{sq.number} {sub.sub_label}:</b> {_strip_emojis(sub.model_answer)} "
                        f"<i>[Дескриптор: {_strip_emojis(crit)} — {sub.allocated_marks} балл]</i>"
                    )
        story.append(
            make_callout_block(
                "БАҒАЛАУ КРИТЕРИЙЛЕРІ МЕН ДЕСКРИПТОРЛАР",
                "<br/>".join(sol_lines),
                bg_hex="#f8fafc",
                accent_hex="#1e293b",
                header_bg_hex="#0f172a",
                base_styles=base_styles,
            )
        )

    # 5. Formula Cheat Sheet (Формулалар шпаргалкасы - Continuous flow)
    if h_obj.formula_cheat_sheet:
        story.append(Spacer(1, 14))
        story.append(Paragraph("<b>ЖИЫНТЫҚ ФОРМУЛАЛАР ПАРАҒЫ (ШПАРГАЛКА)</b>", h1_style))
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

    # 6. Trilingual Glossary (Үш тілді сөздік: KZ / RU / EN - Continuous flow)
    if h_obj.trilingual_glossary:
        story.append(Spacer(1, 14))
        story.append(Paragraph("<b>ҮШ ТІЛДІ АКАДЕМИЯЛЫҚ СӨЗДІК (KZ / RU / EN)</b>", h1_style))
        story.append(
            HRFlowable(width="100%", thickness=1.0, color=colors.HexColor("#cbd5e1"), spaceAfter=10)
        )
        terms_tuples = [(t.kz, t.ru, t.en) for t in h_obj.trilingual_glossary]
        glossary_table = build_trilingual_glossary_table(terms_tuples)
        story.append(glossary_table)

    canvas_factory = create_canvas_factory(
        subject=subj_str,
        topic=meta.title,
        standard=meta.curriculum_standard or "ТЖБ / СОЧ / ҰБТ",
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


def export_docx(notes: dict[str, Any], infographic_png: bytes | None = None) -> bytes:
    """Export study notes to Microsoft Word (.docx) document."""
    doc = docx.Document()

    # Style definitions
    normal_style = doc.styles["Normal"]
    normal_font = normal_style.font
    normal_font.name = "Calibri"
    normal_font.size = Pt(11)
    normal_font.color.rgb = RGBColor(0x33, 0x41, 0x55)

    # Document Header
    subject_p = doc.add_paragraph()
    subj_run = subject_p.add_run(f"ПРЕДМЕТ: {notes.get('subject', 'Общее').upper()}")
    subj_run.bold = True
    subj_run.font.size = Pt(10)
    subj_run.font.color.rgb = RGBColor(0x3B, 0x82, 0xF6)

    title_p = doc.add_heading(level=1)
    title_run = title_p.add_run(notes.get("title", "Конспект"))
    title_run.font.name = "Calibri"
    title_run.font.size = Pt(20)
    title_run.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)

    # Embedded Infographic (if provided)
    if infographic_png:
        try:
            doc.add_picture(io.BytesIO(infographic_png), width=Inches(6.2))
            doc.add_paragraph()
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
            doc.add_paragraph(clean)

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

    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf.read()


def export_html(notes: dict[str, Any], infographic_svg: str | None = None) -> str:
    """Export study notes to responsive, printable HTML5 document."""
    title = html.escape(notes.get("title", "Конспект"))
    subject = html.escape(notes.get("subject", "Общее"))
    formulas = notes.get("formulas", [])
    summary = notes.get("summary", "")
    cards = notes.get("cards", [])

    # Format formulas
    formula_items = "".join(
        f'<div class="formula-badge"><code>{html.escape(f)}</code>'
        f'<button class="copy-btn" title="Копировать" onclick="navigator.clipboard.writeText(this.previousElementSibling.innerText); this.innerText=\'✓\'; setTimeout(()=>this.innerText=\'📋\', 1500)">📋</button></div>'
        for f in formulas
    )

    # Format summary (convert markdown bold and inline code)
    paragraphs = summary.split("\n\n")
    summary_html_parts = []
    for p in paragraphs:
        clean = p.strip()
        if not clean:
            continue
        escaped = html.escape(clean)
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

    svg_section = (
        f'<div class="infographic-container">{infographic_svg}</div>' if infographic_svg else ""
    )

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
    <h2>Ключевые формулы и законы</h2>
    <div class="formulas-wrap">{formula_items}</div>
    <h2>Теоретический конспект</h2>
    <div class="summary-wrap">{summary_html}</div>
    <h2>Карточки для самопроверки</h2>
    <div class="cards-wrap">{cards_html}</div>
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
