"""app/sheets_generator.py - Academic Excel (.xlsx) spreadsheet generator.

Generates publication-quality .xlsx calculation workbooks based on study notes,
scientific experiments, and curriculum data using openpyxl:
  1. Professional academic typography (Slate-800 header, Slate-50 zebra rows, Segoe UI).
  2. Native Excel formulas (=SUM, =AVERAGE, =COUNTIF, =MAX, =MIN, and physics equations).
  3. Interactive embedded charts (LineChart for kinematics/time series, BarChart for progress).
  4. Multi-sheet structure (Sheet 1: Calculations & Models, Sheet 2: Theory & Reference).
  5. Auto-adjusted column widths and proper number formatting.
"""

from __future__ import annotations

import io
import re
from typing import Any

import openpyxl
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# Design system constants (Slate & Academic Tone)
FONT_FAMILY = "Segoe UI"
COLOR_HEADER_BG = "1E293B"  # Slate-800
COLOR_HEADER_TEXT = "FFFFFF"  # White
COLOR_SUBHEADER_BG = "F1F5F9"  # Slate-100
COLOR_ZEBRA = "F8FAFC"  # Slate-50
COLOR_WHITE = "FFFFFF"
COLOR_BORDER = "CBD5E1"  # Slate-300
COLOR_PRIMARY = "2563EB"  # Royal Blue
COLOR_ACCENT = "059669"  # Emerald
COLOR_TOTAL_BG = "EFF6FF"  # Blue-50
COLOR_TEXT_MAIN = "0F172A"  # Slate-900
COLOR_TEXT_MUTED = "64748B"  # Slate-500

THIN_BORDER = Border(
    left=Side(style="thin", color=COLOR_BORDER),
    right=Side(style="thin", color=COLOR_BORDER),
    top=Side(style="thin", color=COLOR_BORDER),
    bottom=Side(style="thin", color=COLOR_BORDER),
)

DOUBLE_BOTTOM_BORDER = Border(
    left=Side(style="thin", color=COLOR_BORDER),
    right=Side(style="thin", color=COLOR_BORDER),
    top=Side(style="thin", color=COLOR_BORDER),
    bottom=Side(style="double", color=COLOR_PRIMARY),
)


def _clean_str(text: Any) -> str:
    """Strips markdown and cleans string for spreadsheet cells."""
    if text is None:
        return ""
    s = str(text)
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"`(.+?)`", r"\1", s)
    s = re.sub(r"^#+\s*", "", s, flags=re.MULTILINE)
    return s.strip()


def auto_fit_columns(ws: Any, min_width: int = 12, max_width: int = 48) -> None:
    """Dynamically adjusts column widths based on contents so no text/numbers are clipped."""
    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        max_len = 0
        for cell in col:
            val_str = str(cell.value or "")
            if cell.number_format and cell.number_format != "General":
                val_str += "    "
            if "\n" in val_str:
                lines = val_str.split("\n")
                line_max = max(len(line_item) for line_item in lines)
                max_len = max(max_len, line_max)
            else:
                max_len = max(max_len, len(val_str))
        adjusted = max(min_width, min(max_len + 3, max_width))
        ws.column_dimensions[col_letter].width = adjusted


def apply_card_header(
    ws: Any,
    title: str,
    subtitle: str,
    subject: str,
    max_col: int = 6,
) -> int:
    """Draws uniform academic title banner at the top of the worksheet.

    Returns the next available row index.
    """
    ws.views.sheetView[0].showGridLines = True
    end_col_letter = get_column_letter(max_col)

    # 1. Top Title Banner
    ws.merge_cells(f"A1:{end_col_letter}1")
    cell_a1 = ws["A1"]
    cell_a1.value = _clean_str(title).upper()
    cell_a1.font = Font(name=FONT_FAMILY, size=14, bold=True, color=COLOR_HEADER_TEXT)
    cell_a1.fill = PatternFill(
        start_color=COLOR_HEADER_BG, end_color=COLOR_HEADER_BG, fill_type="solid"
    )
    cell_a1.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 30

    # 2. Subtitle / Metadata row
    ws.merge_cells(f"A2:{end_col_letter}2")
    cell_a2 = ws["A2"]
    sub_text = (
        f"ПРЕДМЕТ: {subject.upper()}  |  {_clean_str(subtitle)}  |  Knowly AI Academic Sheets"
        if subtitle
        else f"ПРЕДМЕТ: {subject.upper()}  |  Расчетная математическая модель  |  Knowly AI Academic Sheets"
    )
    cell_a2.value = sub_text
    cell_a2.font = Font(name=FONT_FAMILY, size=10, bold=False, color=COLOR_TEXT_MUTED)
    cell_a2.fill = PatternFill(
        start_color=COLOR_SUBHEADER_BG,
        end_color=COLOR_SUBHEADER_BG,
        fill_type="solid",
    )
    cell_a2.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = 20

    ws.row_dimensions[3].height = 10
    return 4


def build_kinematics_sheet(wb: openpyxl.Workbook, title: str, subject: str) -> None:
    """Builds an interactive kinematic simulation table with motion formulas and LineChart."""
    ws = wb.active
    ws.title = "Модель движения"
    next_r = apply_card_header(
        ws,
        title=title or "Кинематика прямолинейного равноускоренного движения",
        subtitle="Динамический расчет скорости, перемещения и кинетической энергии",
        subject=subject,
        max_col=6,
    )

    # Parameters Card
    ws[f"A{next_r}"] = "ПАРАМЕТРЫ МОДЕЛИ"
    ws[f"A{next_r}"].font = Font(name=FONT_FAMILY, size=11, bold=True, color=COLOR_PRIMARY)
    ws.merge_cells(f"A{next_r}:B{next_r}")

    params = [
        ("Начальная скорость v₀ (м/с):", 12.0),
        ("Ускорение a (м/с²):", 2.5),
        ("Масса тела m (кг):", 1400.0),
    ]

    r = next_r + 1
    for p_name, p_val in params:
        ws[f"A{r}"] = p_name
        ws[f"A{r}"].font = Font(name=FONT_FAMILY, size=10, bold=True, color=COLOR_TEXT_MAIN)
        ws[f"A{r}"].fill = PatternFill(start_color=COLOR_SUBHEADER_BG, fill_type="solid")
        ws[f"A{r}"].border = THIN_BORDER

        ws[f"B{r}"] = p_val
        ws[f"B{r}"].font = Font(name=FONT_FAMILY, size=10, bold=True, color=COLOR_PRIMARY)
        ws[f"B{r}"].alignment = Alignment(horizontal="right")
        ws[f"B{r}"].border = THIN_BORDER
        ws[f"B{r}"].number_format = "#,##0.0"
        r += 1

    # Table Header
    r += 1
    header_r = r
    headers = [
        "Время t (с)",
        "Скорость v (м/с)",
        "Перемещение s (м)",
        "Ускорение a (м/с²)",
        "Импульс p (кг·м/с)",
        "Кинетическая Eₖ (кДж)",
    ]

    for col_idx, h_text in enumerate(headers, start=1):
        cell = ws.cell(row=header_r, column=col_idx, value=h_text)
        cell.font = Font(name=FONT_FAMILY, size=10.5, bold=True, color=COLOR_HEADER_TEXT)
        cell.fill = PatternFill(start_color=COLOR_HEADER_BG, fill_type="solid")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = THIN_BORDER
    ws.row_dimensions[header_r].height = 28

    data_start = header_r + 1
    # Data rows: t from 0 to 10 seconds
    for t_step in range(11):
        curr_r = data_start + t_step
        bg_col = COLOR_ZEBRA if t_step % 2 == 1 else COLOR_WHITE
        fill_zebra = PatternFill(start_color=bg_col, fill_type="solid")

        # t
        c_t = ws.cell(row=curr_r, column=1, value=float(t_step))
        c_t.number_format = "0.0"
        c_t.alignment = Alignment(horizontal="center")

        # v = v0 + a*t -> formula: =B$5 + B$6*A{curr_r}
        c_v = ws.cell(row=curr_r, column=2, value=f"=B$5+B$6*A{curr_r}")
        c_v.number_format = "#,##0.00"
        c_v.alignment = Alignment(horizontal="right")

        # s = v0*t + 0.5*a*t^2 -> formula: =B$5*A{curr_r} + 0.5*B$6*(A{curr_r}^2)
        c_s = ws.cell(row=curr_r, column=3, value=f"=B$5*A{curr_r}+0.5*B$6*(A{curr_r}^2)")
        c_s.number_format = "#,##0.00"
        c_s.alignment = Alignment(horizontal="right")

        # a = const -> formula: =B$6
        c_a = ws.cell(row=curr_r, column=4, value="=B$6")
        c_a.number_format = "#,##0.0"
        c_a.alignment = Alignment(horizontal="center")

        # p = m*v -> formula: =B$7*B{curr_r}
        c_p = ws.cell(row=curr_r, column=5, value=f"=B$7*B{curr_r}")
        c_p.number_format = "#,##0.0"
        c_p.alignment = Alignment(horizontal="right")

        # E_k = 0.5*m*v^2 / 1000 -> formula: =0.5*B$7*(B{curr_r}^2)/1000
        c_ek = ws.cell(row=curr_r, column=6, value=f"=0.5*B$7*(B{curr_r}^2)/1000")
        c_ek.number_format = "#,##0.00"
        c_ek.alignment = Alignment(horizontal="right")

        for c_idx in range(1, 7):
            cell = ws.cell(row=curr_r, column=c_idx)
            cell.font = Font(name=FONT_FAMILY, size=10, color=COLOR_TEXT_MAIN)
            cell.fill = fill_zebra
            cell.border = THIN_BORDER
        ws.row_dimensions[curr_r].height = 20

    data_end = data_start + 10

    # Summary Row: AVERAGE & MAX & COUNT
    avg_r = data_end + 1
    ws.cell(row=avg_r, column=1, value="СРЕДНЕЕ")
    ws.cell(row=avg_r, column=2, value=f"=AVERAGE(B{data_start}:B{data_end})")
    ws.cell(row=avg_r, column=3, value=f"=AVERAGE(C{data_start}:C{data_end})")
    ws.cell(row=avg_r, column=4, value=f"=AVERAGE(D{data_start}:D{data_end})")
    ws.cell(row=avg_r, column=5, value=f"=AVERAGE(E{data_start}:E{data_end})")
    ws.cell(row=avg_r, column=6, value=f"=AVERAGE(F{data_start}:F{data_end})")

    for col_idx in range(1, 7):
        cell = ws.cell(row=avg_r, column=col_idx)
        cell.font = Font(name=FONT_FAMILY, size=10.5, bold=True, color=COLOR_PRIMARY)
        cell.fill = PatternFill(start_color=COLOR_TOTAL_BG, fill_type="solid")
        cell.border = THIN_BORDER
        if col_idx > 1:
            cell.alignment = Alignment(horizontal="right")
            cell.number_format = "#,##0.00"
        else:
            cell.alignment = Alignment(horizontal="center")

    max_r = avg_r + 1
    ws.cell(row=max_r, column=1, value="МАКСИМУМ")
    ws.cell(row=max_r, column=2, value=f"=MAX(B{data_start}:B{data_end})")
    ws.cell(row=max_r, column=3, value=f"=MAX(C{data_start}:C{data_end})")
    ws.cell(row=max_r, column=4, value=f"=MAX(D{data_start}:D{data_end})")
    ws.cell(row=max_r, column=5, value=f"=MAX(E{data_start}:E{data_end})")
    ws.cell(row=max_r, column=6, value=f"=MAX(F{data_start}:F{data_end})")

    for col_idx in range(1, 7):
        cell = ws.cell(row=max_r, column=col_idx)
        cell.font = Font(name=FONT_FAMILY, size=10.5, bold=True, color=COLOR_ACCENT)
        cell.fill = PatternFill(start_color=COLOR_TOTAL_BG, fill_type="solid")
        cell.border = DOUBLE_BOTTOM_BORDER
        if col_idx > 1:
            cell.alignment = Alignment(horizontal="right")
            cell.number_format = "#,##0.00"
        else:
            cell.alignment = Alignment(horizontal="center")

    # Add LineChart: Velocity and Distance vs Time
    chart = LineChart()
    chart.title = "График скорости v(t) и перемещения s(t)"
    chart.style = 13
    chart.y_axis.title = "Значение величины (м/с, м)"
    chart.x_axis.title = "Время t (с)"
    chart.width = 16
    chart.height = 9.5

    data_ref = Reference(ws, min_col=2, min_row=header_r, max_col=3, max_row=data_end)
    cats_ref = Reference(ws, min_col=1, min_row=data_start, max_row=data_end)
    chart.add_data(data_ref, titles_from_data=True)
    chart.set_categories(cats_ref)
    ws.add_chart(chart, "H4")


def build_coulomb_sheet(wb: openpyxl.Workbook, title: str, subject: str) -> None:
    """Builds Coulomb electrostatic interaction calculation table with hyperbolic force curve."""
    ws = wb.active
    ws.title = "Закон Кулона"
    next_r = apply_card_header(
        ws,
        title=title or "Закон Кулона и электростатическое взаимодействие",
        subtitle="Расчет силы взаимодействия точечных зарядов и напряженности поля",
        subject=subject,
        max_col=5,
    )

    # Parameters Card
    ws[f"A{next_r}"] = "ФИЗИЧЕСКИЕ КОНСТАНТЫ И ЗАРЯДЫ"
    ws[f"A{next_r}"].font = Font(name=FONT_FAMILY, size=11, bold=True, color=COLOR_PRIMARY)
    ws.merge_cells(f"A{next_r}:B{next_r}")

    params = [
        ("Коэффициент пропорциональности k (Н·м²/Кл²):", 8.98755e9),
        ("Заряд q₁ (Кл):", 2.0e-6),
        ("Заряд q₂ (Кл):", 3.0e-6),
    ]

    r = next_r + 1
    for p_name, p_val in params:
        ws[f"A{r}"] = p_name
        ws[f"A{r}"].font = Font(name=FONT_FAMILY, size=10, bold=True, color=COLOR_TEXT_MAIN)
        ws[f"A{r}"].fill = PatternFill(start_color=COLOR_SUBHEADER_BG, fill_type="solid")
        ws[f"A{r}"].border = THIN_BORDER

        ws[f"B{r}"] = p_val
        ws[f"B{r}"].font = Font(name=FONT_FAMILY, size=10, bold=True, color=COLOR_PRIMARY)
        ws[f"B{r}"].alignment = Alignment(horizontal="right")
        ws[f"B{r}"].border = THIN_BORDER
        ws[f"B{r}"].number_format = "0.00E+00"
        r += 1

    # Table Header
    r += 1
    header_r = r
    headers = [
        "Расстояние r (м)",
        "Сила Кулона F (Н)",
        "Потенц. энергия W (Дж)",
        "Напряженность E₁ (В/м)",
        "Напряженность E₂ (В/м)",
    ]

    for col_idx, h_text in enumerate(headers, start=1):
        cell = ws.cell(row=header_r, column=col_idx, value=h_text)
        cell.font = Font(name=FONT_FAMILY, size=10.5, bold=True, color=COLOR_HEADER_TEXT)
        cell.fill = PatternFill(start_color=COLOR_HEADER_BG, fill_type="solid")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = THIN_BORDER
    ws.row_dimensions[header_r].height = 28

    data_start = header_r + 1
    distances = [0.05, 0.08, 0.10, 0.12, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50]

    for idx, dist in enumerate(distances):
        curr_r = data_start + idx
        bg_col = COLOR_ZEBRA if idx % 2 == 1 else COLOR_WHITE
        fill_zebra = PatternFill(start_color=bg_col, fill_type="solid")

        # r
        c_r = ws.cell(row=curr_r, column=1, value=dist)
        c_r.number_format = "0.00"
        c_r.alignment = Alignment(horizontal="center")

        # F = k * q1 * q2 / r^2 -> formula: =B$5 * B$6 * B$7 / (A{curr_r}^2)
        c_f = ws.cell(row=curr_r, column=2, value=f"=B$5*B$6*B$7/(A{curr_r}^2)")
        c_f.number_format = "#,##0.000"
        c_f.alignment = Alignment(horizontal="right")

        # W = k * q1 * q2 / r -> formula: =B$5 * B$6 * B$7 / A{curr_r}
        c_w = ws.cell(row=curr_r, column=3, value=f"=B$5*B$6*B$7/A{curr_r}")
        c_w.number_format = "#,##0.000"
        c_w.alignment = Alignment(horizontal="right")

        # E1 = k * q1 / r^2 -> formula: =B$5 * B$6 / (A{curr_r}^2)
        c_e1 = ws.cell(row=curr_r, column=4, value=f"=B$5*B$6/(A{curr_r}^2)")
        c_e1.number_format = "#,##0.0"
        c_e1.alignment = Alignment(horizontal="right")

        # E2 = k * q2 / r^2 -> formula: =B$5 * B$7 / (A{curr_r}^2)
        c_e2 = ws.cell(row=curr_r, column=5, value=f"=B$5*B$7/(A{curr_r}^2)")
        c_e2.number_format = "#,##0.0"
        c_e2.alignment = Alignment(horizontal="right")

        for c_idx in range(1, 6):
            cell = ws.cell(row=curr_r, column=c_idx)
            cell.font = Font(name=FONT_FAMILY, size=10, color=COLOR_TEXT_MAIN)
            cell.fill = fill_zebra
            cell.border = THIN_BORDER
        ws.row_dimensions[curr_r].height = 20

    data_end = data_start + len(distances) - 1

    # Average and Maximum summary
    avg_r = data_end + 1
    ws.cell(row=avg_r, column=1, value="СРЕДНЕЕ")
    ws.cell(row=avg_r, column=2, value=f"=AVERAGE(B{data_start}:B{data_end})")
    ws.cell(row=avg_r, column=3, value=f"=AVERAGE(C{data_start}:C{data_end})")
    ws.cell(row=avg_r, column=4, value=f"=AVERAGE(D{data_start}:D{data_end})")
    ws.cell(row=avg_r, column=5, value=f"=AVERAGE(E{data_start}:E{data_end})")

    for col_idx in range(1, 6):
        cell = ws.cell(row=avg_r, column=col_idx)
        cell.font = Font(name=FONT_FAMILY, size=10.5, bold=True, color=COLOR_PRIMARY)
        cell.fill = PatternFill(start_color=COLOR_TOTAL_BG, fill_type="solid")
        cell.border = THIN_BORDER
        if col_idx > 1:
            cell.alignment = Alignment(horizontal="right")
            cell.number_format = "#,##0.00"
        else:
            cell.alignment = Alignment(horizontal="center")

    max_r = avg_r + 1
    ws.cell(row=max_r, column=1, value="МАКСИМУМ")
    ws.cell(row=max_r, column=2, value=f"=MAX(B{data_start}:B{data_end})")
    ws.cell(row=max_r, column=3, value=f"=MAX(C{data_start}:C{data_end})")
    ws.cell(row=max_r, column=4, value=f"=MAX(D{data_start}:D{data_end})")
    ws.cell(row=max_r, column=5, value=f"=MAX(E{data_start}:E{data_end})")

    for col_idx in range(1, 6):
        cell = ws.cell(row=max_r, column=col_idx)
        cell.font = Font(name=FONT_FAMILY, size=10.5, bold=True, color=COLOR_ACCENT)
        cell.fill = PatternFill(start_color=COLOR_TOTAL_BG, fill_type="solid")
        cell.border = DOUBLE_BOTTOM_BORDER
        if col_idx > 1:
            cell.alignment = Alignment(horizontal="right")
            cell.number_format = "#,##0.00"
        else:
            cell.alignment = Alignment(horizontal="center")

    # Add Chart: Force vs Distance curve
    chart = LineChart()
    chart.title = "Зависимость силы взаимодействия F от расстояния r"
    chart.style = 13
    chart.y_axis.title = "Сила F (Н)"
    chart.x_axis.title = "Расстояние r (м)"
    chart.width = 16
    chart.height = 9.5

    data_ref = Reference(ws, min_col=2, min_row=header_r, max_row=data_end)
    cats_ref = Reference(ws, min_col=1, min_row=data_start, max_row=data_end)
    chart.add_data(data_ref, titles_from_data=True)
    chart.set_categories(cats_ref)
    ws.add_chart(chart, "G4")


def build_study_progress_sheet(
    wb: openpyxl.Workbook,
    title: str,
    subject: str,
    cards: list[dict[str, str]] | None = None,
) -> None:
    """Builds a study progress, gradebook, and mastery tracking sheet with SUM, AVERAGE, COUNTIF."""
    ws = wb.active
    ws.title = "Учебный прогресс"
    next_r = apply_card_header(
        ws,
        title=title or "Учебный план и освоение разделов",
        subtitle="Контроль времени занятий, карточек FSRS и процента освоения тем",
        subject=subject,
        max_col=6,
    )

    header_r = next_r
    headers = [
        "№ раздела",
        "Тема модуля / раздела",
        "Время занятий (мин)",
        "Карточек FSRS",
        "Балл освоения (%)",
        "Статус освоения",
    ]

    for col_idx, h_text in enumerate(headers, start=1):
        cell = ws.cell(row=header_r, column=col_idx, value=h_text)
        cell.font = Font(name=FONT_FAMILY, size=10.5, bold=True, color=COLOR_HEADER_TEXT)
        cell.fill = PatternFill(start_color=COLOR_HEADER_BG, fill_type="solid")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = THIN_BORDER
    ws.row_dimensions[header_r].height = 28

    if cards:
        modules = []
        for idx, card in enumerate(cards, start=1):
            q_text = _clean_str(card.get("q", ""))
            a_text = _clean_str(card.get("a", ""))
            module_name = f"{q_text}: {a_text}" if a_text else q_text
            study_time = max(20, min(60, 15 + len(module_name) // 4))
            fsrs_count = max(4, min(20, 6 + idx * 2))
            score = round(max(0.70, 0.95 - (idx - 1) * 0.05), 2)
            modules.append((f"1.{idx}", module_name, study_time, fsrs_count, score))
    else:
        modules = [
            ("1.1", "Понятийный аппарат и базовые законы", 45, 12, 0.95),
            ("1.2", "Математическая модель и расчетные формулы", 60, 18, 0.88),
            ("1.3", "Графическое представление и проекции", 50, 14, 0.82),
            ("2.1", "Решение типовых расчетных задач", 75, 20, 0.78),
            ("2.2", "Олимпиадные и комбинированные задачи", 90, 24, 0.65),
            ("2.3", "Лабораторный практикум и погрешности", 40, 10, 0.92),
            ("3.1", "Интервальное повторение и самопроверка", 35, 16, 0.90),
        ]

    data_start = header_r + 1
    for idx, (m_id, m_name, m_time, m_cards, m_score) in enumerate(modules):
        curr_r = data_start + idx
        bg_col = COLOR_ZEBRA if idx % 2 == 1 else COLOR_WHITE
        fill_zebra = PatternFill(start_color=bg_col, fill_type="solid")

        c_id = ws.cell(row=curr_r, column=1, value=m_id)
        c_id.alignment = Alignment(horizontal="center")

        c_name = ws.cell(row=curr_r, column=2, value=m_name)
        c_name.alignment = Alignment(horizontal="left")

        c_time = ws.cell(row=curr_r, column=3, value=m_time)
        c_time.number_format = "#,##0"
        c_time.alignment = Alignment(horizontal="right")

        c_cards = ws.cell(row=curr_r, column=4, value=m_cards)
        c_cards.number_format = "#,##0"
        c_cards.alignment = Alignment(horizontal="right")

        c_score = ws.cell(row=curr_r, column=5, value=m_score)
        c_score.number_format = "0.0%"
        c_score.alignment = Alignment(horizontal="right")

        # Status: =IF(E{curr_r}>=0.8, "Освоено", "Требует повторения")
        c_status = ws.cell(
            row=curr_r,
            column=6,
            value=f'=IF(E{curr_r}>=0.8, "Освоено", "Требует повторения")',
        )
        c_status.alignment = Alignment(horizontal="center")

        for c_idx in range(1, 7):
            cell = ws.cell(row=curr_r, column=c_idx)
            cell.font = Font(name=FONT_FAMILY, size=10, color=COLOR_TEXT_MAIN)
            cell.fill = fill_zebra
            cell.border = THIN_BORDER
        ws.row_dimensions[curr_r].height = 20

    data_end = data_start + len(modules) - 1

    # Total Sum Row: =SUM(...)
    total_r = data_end + 1
    ws.cell(row=total_r, column=1, value="ИТОГО")
    ws.cell(row=total_r, column=2, value="Суммарные показатели курса")
    ws.cell(row=total_r, column=3, value=f"=SUM(C{data_start}:C{data_end})")
    ws.cell(row=total_r, column=4, value=f"=SUM(D{data_start}:D{data_end})")
    ws.cell(row=total_r, column=5, value=f"=AVERAGE(E{data_start}:E{data_end})")
    ws.cell(
        row=total_r,
        column=6,
        value=f'=COUNTIF(F{data_start}:F{data_end}, "Освоено") & " из {len(modules)}"',
    )

    for col_idx in range(1, 7):
        cell = ws.cell(row=total_r, column=col_idx)
        cell.font = Font(name=FONT_FAMILY, size=10.5, bold=True, color=COLOR_PRIMARY)
        cell.fill = PatternFill(start_color=COLOR_TOTAL_BG, fill_type="solid")
        cell.border = DOUBLE_BOTTOM_BORDER
        if col_idx in (3, 4):
            cell.number_format = "#,##0"
            cell.alignment = Alignment(horizontal="right")
        elif col_idx == 5:
            cell.number_format = "0.0%"
            cell.alignment = Alignment(horizontal="right")
        elif col_idx == 6:
            cell.alignment = Alignment(horizontal="center")

    # Add BarChart: Topic vs Mastery %
    chart = BarChart()
    chart.type = "col"
    chart.style = 10
    chart.title = "Балл освоения тем курса (%)"
    chart.y_axis.title = "Освоение (%)"
    chart.x_axis.title = "Модули"
    chart.width = 16
    chart.height = 9.5

    data_ref = Reference(ws, min_col=5, min_row=header_r, max_row=data_end)
    cats_ref = Reference(ws, min_col=1, min_row=data_start, max_row=data_end)
    chart.add_data(data_ref, titles_from_data=True)
    chart.set_categories(cats_ref)
    ws.add_chart(chart, "H4")


def build_reference_sheet(
    wb: openpyxl.Workbook,
    notes: dict[str, Any],
    title: str,
    subject: str,
) -> None:
    """Builds Sheet 2: Theoretical Reference & Formula Handbook."""
    ws = wb.create_sheet(title="Справочник и теория")
    next_r = apply_card_header(
        ws,
        title=f"Теоретический справочник: {title}",
        subtitle="Формулы, определения и контрольные вопросы",
        subject=subject,
        max_col=4,
    )

    is_physics = any(
        k in f"{title} {subject}".lower()
        for k in ("физик", "механик", "кинематик", "динамик", "астрон")
    )

    raw_formulas = notes.get("formulas") or []
    if raw_formulas:
        section_title = "КЛЮЧЕВЫЕ ФОРМУЛЫ И ЗАКОНЫ"
        formulas = raw_formulas
    elif is_physics:
        section_title = "КЛЮЧЕВЫЕ ФОРМУЛЫ И ЗАКОНЫ"
        formulas = [
            "v(t) = v_0 + at — расчет скорости",
            "s = v_0 t + at^2 / 2 — перемещение",
            "E_k = m v^2 / 2 — кинетическая энергия",
        ]
    else:
        section_title = "ОПОРНЫЕ ПОНЯТИЯ И ТЕЗИСЫ"
        summary_text = notes.get("summary") or ""
        formulas = []
        if summary_text:
            paras = [p.strip() for p in summary_text.split("\n\n") if p.strip()]
            formulas = [
                re.sub(r"^[•\-* \d.]+", "", p.split("\n")[0]).strip()
                for p in paras[:4]
                if p.strip()
            ]
        if not formulas:
            formulas = [
                f"Теоретический и исторический контекст темы «{title}»",
                f"Систематизация понятийного аппарата дисциплины «{subject}»",
                "Анализ источников и формирование итоговых выводов",
            ]

    # 1. Formulas Reference Block
    ws[f"A{next_r}"] = section_title
    ws[f"A{next_r}"].font = Font(name=FONT_FAMILY, size=11, bold=True, color=COLOR_PRIMARY)
    ws.merge_cells(f"A{next_r}:D{next_r}")

    r = next_r + 1
    for idx, f_item in enumerate(formulas, start=1):
        ws[f"A{r}"] = f"№ {idx}"
        ws[f"A{r}"].alignment = Alignment(horizontal="center")
        ws[f"A{r}"].font = Font(name=FONT_FAMILY, size=10, bold=True, color=COLOR_PRIMARY)
        ws[f"A{r}"].border = THIN_BORDER

        ws[f"B{r}"] = _clean_str(f_item)
        ws[f"B{r}"].font = Font(name=FONT_FAMILY, size=10, bold=True, color=COLOR_TEXT_MAIN)
        ws[f"B{r}"].border = THIN_BORDER
        ws.merge_cells(f"B{r}:D{r}")
        r += 1

    # 2. Flashcards / Self-Check Questions
    r += 1
    ws[f"A{r}"] = "КАРТОЧКИ ДЛЯ САМОПРОВЕРКИ"
    ws[f"A{r}"].font = Font(name=FONT_FAMILY, size=11, bold=True, color=COLOR_ACCENT)
    ws.merge_cells(f"A{r}:D{r}")

    cards = notes.get("cards") or []
    if not cards:
        if is_physics:
            cards = [
                {
                    "q": "В чем физический смысл ускорения?",
                    "a": "Скорость изменения вектора скорости за единицу времени.",
                },
                {
                    "q": "Как перевести км/ч в м/с?",
                    "a": "Разделить значение скорости на 3.6 (например, 72 км/ч = 20 м/с).",
                },
            ]
        else:
            cards = [
                {
                    "q": f"В чем основная суть темы «{title}»?",
                    "a": f"Изучение ключевых понятий, взаимосвязей и явлений в рамках предмета {subject}.",
                },
                {
                    "q": f"Какие главные выводы следует сделать по теме «{title}»?",
                    "a": "Систематизация теоретических положений и их практическое применение.",
                },
            ]

    r += 1
    for c_idx, card in enumerate(cards[:4], start=1):
        ws[f"A{r}"] = f"В-{c_idx}"
        ws[f"A{r}"].alignment = Alignment(horizontal="center")
        ws[f"A{r}"].font = Font(name=FONT_FAMILY, size=10, bold=True, color=COLOR_ACCENT)
        ws[f"A{r}"].border = THIN_BORDER

        ws[f"B{r}"] = f"Вопрос: {_clean_str(card.get('q', ''))}"
        ws[f"B{r}"].font = Font(name=FONT_FAMILY, size=10, bold=True, color=COLOR_TEXT_MAIN)
        ws[f"B{r}"].border = THIN_BORDER
        ws.merge_cells(f"B{r}:D{r}")

        r += 1
        ws[f"A{r}"] = "Ответ"
        ws[f"A{r}"].alignment = Alignment(horizontal="center")
        ws[f"A{r}"].font = Font(name=FONT_FAMILY, size=9.5, color=COLOR_TEXT_MUTED)
        ws[f"A{r}"].border = THIN_BORDER

        ws[f"B{r}"] = _clean_str(card.get("a", ""))
        ws[f"B{r}"].font = Font(name=FONT_FAMILY, size=10, color=COLOR_TEXT_MAIN)
        ws[f"B{r}"].border = THIN_BORDER
        ws.merge_cells(f"B{r}:D{r}")
        r += 1

    auto_fit_columns(ws)


def build_checklist_sheet(
    wb: openpyxl.Workbook,
    title: str,
    subject: str,
    items: list[dict[str, Any]] | None = None,
) -> None:
    """Builds a structured task checklist and study action plan workbook with formulas and status badges."""
    ws = wb.active
    ws.title = "Чек-лист задач"

    next_r = apply_card_header(
        ws,
        title=title or "Чек-лист учебных задач и дедлайнов",
        subtitle="Интерактивный список дел с приоритетами, категориями и отслеживанием статуса",
        subject=subject,
        max_col=7,
    )

    # Fallback default items if none provided
    raw_items = items or [
        {
            "title": "Изучить теоретический раздел и формулировки",
            "priority": "Высокий",
            "status": "Выполнено",
            "category": "Теория",
            "due": "Сегодня",
            "notes": "Выписать ключевые понятия в конспект",
        },
        {
            "title": "Разобрать типовые примеры решения задач",
            "priority": "Высокий",
            "status": "В процессе",
            "category": "Практика",
            "due": "Завтра",
            "notes": "Проверить размерности по СИ",
        },
        {
            "title": "Пройти самопроверку по карточкам FSRS",
            "priority": "Средний",
            "status": "Не начато",
            "category": "Повторение",
            "due": "Через 2 дня",
            "notes": "Минимум 5 карточек без ошибок",
        },
        {
            "title": "Подготовить сводный отчет или презентацию",
            "priority": "Низкий",
            "status": "Не начато",
            "category": "Артефакт",
            "due": "До конца недели",
            "notes": "Экспорт в PDF или PPTX",
        },
    ]

    headers = [
        "№",
        "Статус",
        "Задача / Тема",
        "Приоритет",
        "Категория",
        "Срок",
        "Заметки",
    ]
    header_r = next_r + 1

    for col_idx, h_text in enumerate(headers, start=1):
        cell = ws.cell(row=header_r, column=col_idx, value=h_text)
        cell.font = Font(name=FONT_FAMILY, size=10.5, bold=True, color=COLOR_HEADER_TEXT)
        cell.fill = PatternFill(start_color=COLOR_HEADER_BG, fill_type="solid")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = THIN_BORDER
    ws.row_dimensions[header_r].height = 26

    data_start = header_r + 1
    for idx, it in enumerate(raw_items, start=1):
        curr_r = data_start + idx - 1
        bg_col = COLOR_ZEBRA if idx % 2 == 1 else COLOR_WHITE
        fill_zebra = PatternFill(start_color=bg_col, fill_type="solid")

        task_title = it.get("title") or it.get("task") or it.get("name") or f"Учебная задача {idx}"
        status_text = it.get("status") or "Не начато"
        priority_text = it.get("priority") or "Средний"
        cat_text = it.get("category") or "Общее"
        due_text = it.get("due") or it.get("deadline") or "—"
        notes_text = it.get("notes") or it.get("desc") or ""

        # №
        c_num = ws.cell(row=curr_r, column=1, value=idx)
        c_num.alignment = Alignment(horizontal="center")

        # Status
        c_stat = ws.cell(row=curr_r, column=2, value=status_text)
        c_stat.alignment = Alignment(horizontal="center")
        if "выполн" in status_text.lower():
            c_stat.fill = PatternFill(start_color="DCFCE7", fill_type="solid")
            c_stat.font = Font(name=FONT_FAMILY, size=10, bold=True, color="166534")
        elif "процесс" in status_text.lower():
            c_stat.fill = PatternFill(start_color="FEF9C3", fill_type="solid")
            c_stat.font = Font(name=FONT_FAMILY, size=10, bold=True, color="854D0E")
        else:
            c_stat.fill = PatternFill(start_color="F1F5F9", fill_type="solid")
            c_stat.font = Font(name=FONT_FAMILY, size=10, color="475569")

        # Title
        ws.cell(row=curr_r, column=3, value=task_title)

        # Priority
        c_prio = ws.cell(row=curr_r, column=4, value=priority_text)
        c_prio.alignment = Alignment(horizontal="center")
        if "высок" in priority_text.lower():
            c_prio.fill = PatternFill(start_color="FEE2E2", fill_type="solid")
            c_prio.font = Font(name=FONT_FAMILY, size=10, bold=True, color="991B1B")
        elif "средн" in priority_text.lower():
            c_prio.fill = PatternFill(start_color="FEF3C7", fill_type="solid")
            c_prio.font = Font(name=FONT_FAMILY, size=10, bold=True, color="92400E")
        else:
            c_prio.fill = PatternFill(start_color="DBEAFE", fill_type="solid")
            c_prio.font = Font(name=FONT_FAMILY, size=10, bold=True, color="1E40AF")

        # Category
        c_cat = ws.cell(row=curr_r, column=5, value=cat_text)
        c_cat.alignment = Alignment(horizontal="center")

        # Due
        c_due = ws.cell(row=curr_r, column=6, value=due_text)
        c_due.alignment = Alignment(horizontal="center")

        # Notes
        ws.cell(row=curr_r, column=7, value=notes_text)

        for c_idx in (1, 3, 5, 6, 7):
            cell = ws.cell(row=curr_r, column=c_idx)
            cell.font = Font(name=FONT_FAMILY, size=10, color=COLOR_TEXT_MAIN)
            cell.fill = fill_zebra
            cell.border = THIN_BORDER
        ws.cell(row=curr_r, column=2).border = THIN_BORDER
        ws.cell(row=curr_r, column=4).border = THIN_BORDER
        ws.row_dimensions[curr_r].height = 22

    data_end = data_start + len(raw_items) - 1

    # KPI Summary block at bottom
    sum_r = data_end + 2
    ws.merge_cells(f"A{sum_r}:C{sum_r}")
    ws[f"A{sum_r}"] = "СВОДКА ВЫПОЛНЕНИЯ"
    ws[f"A{sum_r}"].font = Font(name=FONT_FAMILY, size=11, bold=True, color=COLOR_PRIMARY)

    r_stat = sum_r + 1
    ws.cell(row=r_stat, column=1, value="Всего задач:")
    ws.cell(row=r_stat, column=2, value=f"=COUNTA(C{data_start}:C{data_end})")
    ws.cell(row=r_stat, column=3, value="Выполнено:")
    ws.cell(row=r_stat, column=4, value=f'=COUNTIF(B{data_start}:B{data_end}, "*Выполн*")')
    ws.cell(row=r_stat, column=5, value="Прогресс:")
    ws.cell(row=r_stat, column=6, value=f"=D{r_stat}/B{r_stat}")
    ws.cell(row=r_stat, column=6).number_format = "0.0%"

    for c_idx in range(1, 7):
        c = ws.cell(row=r_stat, column=c_idx)
        c.font = Font(name=FONT_FAMILY, size=10.5, bold=True, color=COLOR_TEXT_MAIN)
        c.fill = PatternFill(start_color=COLOR_TOTAL_BG, fill_type="solid")
        c.border = DOUBLE_BOTTOM_BORDER
        if c_idx in (2, 4, 6):
            c.alignment = Alignment(horizontal="right")


def generate_checklist_workbook(
    title: str = "Чек-лист задач",
    items: list[dict[str, Any]] | None = None,
    subject: str = "Общее",
    output_path: str | None = None,
) -> bytes:
    """Generates an elegant checklist and action plan workbook with formula stats."""
    wb = openpyxl.Workbook()
    build_checklist_sheet(wb, title=title, subject=subject, items=items)
    auto_fit_columns(wb.active)
    buf = io.BytesIO()
    wb.save(buf)
    file_bytes = buf.getvalue()
    if output_path:
        with open(output_path, "wb") as f:
            f.write(file_bytes)
    return file_bytes


def generate_spreadsheet(
    notes: dict[str, Any] | None = None,
    topic: str = "",
    subject: str = "Общее",
    table_type: str = "auto",
    output_path: str | None = None,
) -> bytes:
    """Generates an academic Excel workbook (.xlsx) with formulas and charts.

    Args:
        notes: Structured study notes dictionary (title, subject, summary, formulas, cards).
        topic: Topic string if notes dict is not passed directly.
        subject: Discipline name (Физика, Биология, Математика, etc.).
        table_type: Template mode ('kinematics', 'coulomb', 'progress', 'auto').
        output_path: Optional file path to save workbook on disk.

    Returns:
        Excel .xlsx workbook file bytes.
    """
    notes = notes or {}
    eff_title = notes.get("title") or notes.get("topic") or topic or "Расчётная таблица"
    eff_subj = notes.get("subject") or subject or "Общее"
    low_title = eff_title.lower()

    wb = openpyxl.Workbook()

    cards = notes.get("cards")

    # Explicit kinematics / coulomb only if table_type matches OR title/subject matches physics
    is_physics = any(
        k in f"{eff_title} {eff_subj}".lower()
        for k in ("физик", "механик", "кинематик", "динамик", "астрон")
    )

    # Route to appropriate academic calculation template
    if table_type == "kinematics" or (
        is_physics
        and any(
            k in low_title
            for k in (
                "кинематик",
                "движени",
                "скорост",
                "ускорени",
                "поезд",
                "автомоб",
                "торможен",
            )
        )
    ):
        build_kinematics_sheet(wb, title=eff_title, subject=eff_subj)
    elif table_type == "coulomb" or any(
        k in low_title for k in ("кулон", "заряд", "электростат", "напряженност")
    ):
        build_coulomb_sheet(wb, title=eff_title, subject=eff_subj)
    elif (
        table_type in ("checklist", "list", "tasks")
        or any(k in low_title for k in ("чек-лист", "чеклист", "список", "задач"))
        or "items" in notes
    ):
        build_checklist_sheet(wb, title=eff_title, subject=eff_subj, items=notes.get("items"))
    elif table_type == "progress" or any(
        k in low_title
        for k in (
            "прогресс",
            "оценк",
            "балл",
            "план",
            "успеваемост",
            "тестирован",
            "модул",
        )
    ):
        build_study_progress_sheet(wb, title=eff_title, subject=eff_subj, cards=cards)
    else:
        # Default smart routing: if explicitly physics, kinematics; otherwise general topic progress/mastery
        if is_physics:
            build_kinematics_sheet(wb, title=eff_title, subject=eff_subj)
        else:
            build_study_progress_sheet(wb, title=eff_title, subject=eff_subj, cards=cards)

    auto_fit_columns(wb.active)

    # Always attach Sheet 2: Theoretical Reference & Handbook
    build_reference_sheet(wb, notes=notes, title=eff_title, subject=eff_subj)

    buf = io.BytesIO()
    wb.save(buf)
    file_bytes = buf.getvalue()

    if output_path:
        with open(output_path, "wb") as f:
            f.write(file_bytes)

    return file_bytes


def export_xlsx(
    notes: dict[str, Any], output_path: str | None = None, table_type: str = "auto"
) -> bytes:
    """Drop-in exporter alias matching export_pdf and export_docx."""
    eff_type = table_type if table_type != "auto" else notes.get("table_type", "auto")
    return generate_spreadsheet(notes=notes, output_path=output_path, table_type=eff_type)
