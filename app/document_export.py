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
    r"[\U0001F300-\U0001FAFF\U0001F600-\U0001F64F\U0001F680-\U0001F6FF\u2600-\u27BF\u2300-\u23FF\uFE0F]"
)


def _strip_emojis(text: str) -> str:
    """Replaces or strips supplementary-plane colour emojis into clean typographic text."""
    if not text:
        return ""
    cleaned = _EMOJI_PATTERN.sub("", text)
    cleaned = re.sub(r" {2,}", " ", cleaned)
    return cleaned.strip()


def _md_to_reportlab(text: str) -> str:
    """Safely convert light markdown (bold, code) to ReportLab XML tags, stripping emojis and using Unicode mono font."""
    # Strip emojis first to prevent glyph corruption / crashes in ReportLab
    text = _strip_emojis(text)
    # Escape XML entities first
    escaped = html.escape(text)
    # Convert bold **text** to <b>text</b>
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
    # Convert inline code `text` to registered Unicode font
    escaped = re.sub(
        r"`(.+?)`",
        rf'<font face="{_FONT_MONO}" color="#2563eb"><b>\1</b></font>',
        escaped,
    )
    return escaped


class NumberedCanvas(canvas.Canvas):
    """Two-pass canvas calculating total page count ('Стр. X из Y') and running header/footer."""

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
        self.saveState()
        self.setFont(_FONT_NORMAL, 8.5)
        self.setFillColor(colors.HexColor("#64748b"))

        page_w, page_h = A4

        # Top running header on multi-page docs
        if total_pages > 1 and self._pageNumber > 1:
            self.drawString(36, page_h - 26, "Knowly AI · Учебные материалы")
            self.setStrokeColor(colors.HexColor("#e2e8f0"))
            self.setLineWidth(0.5)
            self.line(36, page_h - 30, page_w - 36, page_h - 30)

        # Bottom running footer
        self.drawString(36, 22, "Knowly AI")
        page_str = f"Стр. {self._pageNumber} из {total_pages}"
        self.drawRightString(page_w - 36, 22, page_str)
        self.setStrokeColor(colors.HexColor("#e2e8f0"))
        self.setLineWidth(0.5)
        self.line(36, 32, page_w - 36, 32)

        self.restoreState()


def export_pdf(notes: dict[str, Any], infographic_png: bytes | None = None) -> bytes:
    """Export study notes to publication-quality PDF with embedded infographics."""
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

    title_style = ParagraphStyle(
        "StudyTitle",
        parent=base_styles["Heading1"],
        fontName=_FONT_BOLD,
        fontSize=20,
        leading=24,
        textColor=colors.HexColor("#0f172a"),
        spaceAfter=6,
    )

    subject_style = ParagraphStyle(
        "StudySubject",
        parent=base_styles["Normal"],
        fontName=_FONT_BOLD,
        fontSize=10,
        leading=12,
        textColor=colors.HexColor("#3b82f6"),
        spaceAfter=12,
    )

    h2_style = ParagraphStyle(
        "StudyH2",
        parent=base_styles["Heading2"],
        fontName=_FONT_BOLD,
        fontSize=14,
        leading=18,
        textColor=colors.HexColor("#1e293b"),
        spaceBefore=14,
        spaceAfter=8,
    )

    body_style = ParagraphStyle(
        "StudyBody",
        parent=base_styles["Normal"],
        fontName=_FONT_NORMAL,
        fontSize=10,
        leading=15,
        textColor=colors.HexColor("#334155"),
        spaceAfter=6,
    )

    formula_style = ParagraphStyle(
        "StudyFormula",
        parent=base_styles["Normal"],
        fontName=_FONT_BOLD,
        fontSize=11,
        leading=16,
        textColor=colors.HexColor("#1e3a8a"),
    )

    card_q_style = ParagraphStyle(
        "StudyCardQ",
        parent=base_styles["Normal"],
        fontName=_FONT_BOLD,
        fontSize=10,
        leading=14,
        textColor=colors.HexColor("#0f172a"),
    )

    card_a_style = ParagraphStyle(
        "StudyCardA",
        parent=base_styles["Normal"],
        fontName=_FONT_NORMAL,
        fontSize=9.5,
        leading=13.5,
        textColor=colors.HexColor("#475569"),
    )

    story: list[Any] = []

    # Subject badge and title
    subject_text = f"ПРЕДМЕТ: {_strip_emojis(notes.get('subject', 'Общее')).upper()}"
    story.append(Paragraph(html.escape(subject_text), subject_style))
    title_text = _strip_emojis(notes.get("title", "Конспект"))
    story.append(Paragraph(html.escape(title_text), title_style))
    story.append(
        HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#e2e8f0"), spaceAfter=14)
    )

    # Embedded Infographic (if provided) - scaled proportionally
    if infographic_png:
        try:
            pil_img = Image.open(io.BytesIO(infographic_png))
            img_w, img_h = pil_img.size
            if img_w > 0 and img_h > 0:
                max_w, max_h = 480.0, 320.0
                scale = min(max_w / img_w, max_h / img_h)
                w, h = img_w * scale, img_h * scale
                img_stream = io.BytesIO(infographic_png)
                story.append(PlatypusImage(img_stream, width=w, height=h))
                story.append(Spacer(1, 14))
        except Exception:
            pass

    # Formulas table / callout
    formulas = notes.get("formulas", [])
    if formulas:
        story.append(Paragraph("Ключевые формулы и законы", h2_style))
        formula_data = [[Paragraph(f"• {_md_to_reportlab(f)}", formula_style)] for f in formulas]
        t = Table(formula_data, colWidths=[520])
        t.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f0f7ff")),
                    ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#bfdbfe")),
                    ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#dbeafe")),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("LEFTPADDING", (0, 0), (-1, -1), 12),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                ]
            )
        )
        story.append(t)
        story.append(Spacer(1, 10))

    # Summary text
    summary = notes.get("summary", "")
    if summary:
        story.append(Paragraph("Теоретический конспект и примеры", h2_style))
        paragraphs = summary.split("\n\n")
        for p in paragraphs:
            clean_p = p.strip()
            if not clean_p:
                continue
            # If paragraph starts with heading marker like 📌, 💡, ✍️
            story.append(Paragraph(_md_to_reportlab(clean_p), body_style))

    # Flashcards block
    cards = notes.get("cards", [])
    if cards:
        story.append(Paragraph("Карточки для самопроверки", h2_style))
        card_data = []
        for i, card in enumerate(cards, start=1):
            q_para = Paragraph(
                f"<b>Вопрос {i}:</b> {_md_to_reportlab(card.get('q', ''))}", card_q_style
            )
            a_para = Paragraph(f"<b>Ответ:</b> {_md_to_reportlab(card.get('a', ''))}", card_a_style)
            card_data.append([q_para, a_para])

        t_cards = Table(card_data, colWidths=[260, 260])
        t_cards.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
                    ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#cbd5e1")),
                    ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
                    ("TOPPADDING", (0, 0), (-1, -1), 8),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                    ("LEFTPADDING", (0, 0), (-1, -1), 10),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            )
        )
        story.append(t_cards)

    doc.build(story, canvasmaker=NumberedCanvas)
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
