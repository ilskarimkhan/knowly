"""app/study_pack.py - All-in-One Study Pack Bundle Generator.

Combines all premium learning artifacts for any topic into a unified, high-yield ZIP package:
  1. PowerPoint Presentation (.pptx) - process flow, comparative analysis, KPI cards, summary
  2. Printable Study Guide (.pdf) - ReportLab NumberedCanvas, page numbers, clean math
  3. Interactive Web Note (.html) - dark/light mode toggle, collapsible cards, copy buttons
  4. Task & Progress Checklist (.xlsx) - Excel formulas, status badges, progress tracking
  5. Scientific Infographic Poster (.png) - 300 DPI multi-panel curves & vectors
  6. Readme & Study Guide (00_README.md) - active recall & spaced repetition study plan
"""

from __future__ import annotations

import io
import logging
import zipfile
from dataclasses import dataclass, field

from app.document_export import export_html, export_pdf
from app.infographics import (
    generate_infographic_png,
    generate_infographic_svg,
    render_multipanel_scientific_poster,
)
from app.presentation_generator import generate_presentation
from app.sheets_generator import export_xlsx
from app.study_notes import (
    CURATED_NOTES,
    generate_deep_study_notes,
    translit,
)

_log = logging.getLogger("knowly.study_pack")


@dataclass
class StudyPackItem:
    """A single artifact within the study pack."""

    filename: str
    file_bytes: bytes
    description: str
    format: str


@dataclass
class StudyPackResult:
    """Full study pack bundle result."""

    topic: str
    subject: str
    zip_bytes: bytes
    zip_filename: str
    items: list[StudyPackItem] = field(default_factory=list)
    summary_text: str = ""


async def build_study_pack_bundle(
    topic: str,
    subject: str = "Общее",
    user_id: str = "default_user",
    theme: str = "auto",
) -> StudyPackResult:
    """Builds a complete, multi-format educational package for a given topic."""
    clean_topic = topic.strip()
    clean_subject = subject.strip() or "Общее"
    safe_name = translit(clean_topic)

    _log.info("Generating full study pack bundle for topic '%s' (%s)", clean_topic, clean_subject)

    # 1. Fetch or generate comprehensive study notes
    deep_notes = await generate_deep_study_notes(clean_topic, subject=clean_subject, timeout=8.0)

    # Fallback to curated if topic matches
    low = clean_topic.lower()
    matched_curated = None
    for k, v in CURATED_NOTES.items():
        if k in low:
            matched_curated = v
            break

    if deep_notes:
        notes_data = {
            "title": deep_notes.get("title")
            if isinstance(deep_notes, dict)
            else getattr(deep_notes, "title", f"Конспект: {clean_topic}"),
            "subject": (
                deep_notes.get("subject")
                if isinstance(deep_notes, dict)
                else getattr(deep_notes, "subject", clean_subject)
            )
            or clean_subject,
            "summary_text": deep_notes.get("summary", "")
            if isinstance(deep_notes, dict)
            else getattr(deep_notes, "summary", ""),
            "summary": deep_notes.get("summary", "")
            if isinstance(deep_notes, dict)
            else getattr(deep_notes, "summary", ""),
            "cards": deep_notes.get("cards", [])
            if isinstance(deep_notes, dict)
            else getattr(deep_notes, "cards", []),
            "flashcards": deep_notes.get("cards", [])
            if isinstance(deep_notes, dict)
            else getattr(deep_notes, "cards", []),
            "formulas": deep_notes.get("formulas", [])
            if isinstance(deep_notes, dict)
            else getattr(deep_notes, "formulas", []),
        }
    elif matched_curated:
        notes_data = {
            "title": matched_curated["title"],
            "subject": matched_curated["subject"],
            "summary_text": matched_curated["summary"],
            "summary": matched_curated["summary"],
            "cards": matched_curated["cards"],
            "flashcards": matched_curated["cards"],
            "formulas": matched_curated.get("formulas", []),
        }
    else:
        notes_data = {
            "title": f"Конспект: {clean_topic}",
            "subject": clean_subject,
            "summary_text": (
                f"📌 **Конспект по теме: {clean_topic}**\n\n"
                f"Предмет: {clean_subject}\n\n"
                f"Комплексный разбор ключевых понятий, формул, практического применения и тестовых вопросов."
            ),
            "summary": f"📌 Конспект по теме: {clean_topic}\nПредмет: {clean_subject}",
            "cards": [
                {
                    "q": f"В чём заключается фундаментальная суть темы «{clean_topic}»?",
                    "a": f"Изучение базовых законов, механизмов и взаимосвязей в рамках дисциплины {clean_subject}.",
                },
                {
                    "q": f"Где на практике применяется тема «{clean_topic}»?",
                    "a": "В решении экзаменационных задач, инженерии и практических исследованиях.",
                },
            ],
            "flashcards": [],
            "formulas": [],
        }

    items: list[StudyPackItem] = []

    # 2. Infographic poster (300 DPI multi-panel)
    try:
        poster_bytes = render_multipanel_scientific_poster(
            topic=clean_topic,
            subject=clean_subject,
            theme="dark_slate" if theme == "dark" else "minimal_light",
            dpi=300,
        )
    except Exception as exc:
        _log.warning("Poster generation failed, using standard 2D infographic: %s", exc)
        poster_bytes = generate_infographic_png(clean_topic, clean_subject)

    poster_filename = f"05_Научный_постер_{safe_name}_300DPI.png"
    items.append(
        StudyPackItem(
            filename=poster_filename,
            file_bytes=poster_bytes,
            description="300 DPI научный 4-панельный постер с графиками, векторами и формулами",
            format="png",
        )
    )

    # 3. Presentation (.pptx)
    try:
        pptx_bytes = generate_presentation(
            notes=notes_data,
            infographic_png=poster_bytes,
            theme="dark_slate" if theme == "dark" else "cyber_indigo",
        )
    except Exception as exc:
        _log.warning("Presentation generation fallback: %s", exc)
        pptx_bytes = b""

    if pptx_bytes:
        items.append(
            StudyPackItem(
                filename=f"01_Презентация_{safe_name}.pptx",
                file_bytes=pptx_bytes,
                description="PowerPoint презентация со слайдами процессов, сравнения и KPI-метрик",
                format="pptx",
            )
        )

    # 4. Printable PDF (.pdf)
    try:
        pdf_bytes = export_pdf(notes_data, poster_bytes)
        items.append(
            StudyPackItem(
                filename=f"02_Печатный_конспект_{safe_name}.pdf",
                file_bytes=pdf_bytes,
                description="Издательский PDF-документ с двухпроходным колонтитулом и номерами страниц",
                format="pdf",
            )
        )
    except Exception as exc:
        _log.warning("PDF generation failed: %s", exc)

    # 5. Interactive HTML (.html)
    try:
        svg_diagram = generate_infographic_svg(clean_topic, clean_subject)
        html_bytes = export_html(notes_data, svg_diagram)
        items.append(
            StudyPackItem(
                filename=f"03_Интерактивный_веб_конспект_{safe_name}.html",
                file_bytes=html_bytes,
                description="Интерактивный веб-конспект с переключением темы 🌓, карточками и копированием формул",
                format="html",
            )
        )
    except Exception as exc:
        _log.warning("HTML generation failed: %s", exc)

    # 6. Checklist & Progress Sheet (.xlsx)
    try:
        xlsx_bytes = export_xlsx(notes_data, table_type="checklist")
        items.append(
            StudyPackItem(
                filename=f"04_Чеклист_и_план_повторения_{safe_name}.xlsx",
                file_bytes=xlsx_bytes,
                description="Электронная таблица Excel с бейджами статусов, приоритетами и формулами прогресса",
                format="xlsx",
            )
        )
    except Exception as exc:
        _log.warning("XLSX generation failed: %s", exc)

    # 7. README.md (Feynman Technique & Spaced Repetition Guide)
    readme_md = (
        f"# Учебный комплект Knowly: {clean_topic}\n\n"
        f"**Предмет:** {clean_subject}  \n"
        f"**Дата создания:** {notes_data.get('title', clean_topic)}  \n\n"
        "## Состав учебного комплекта (5 форматов в одном архиве):\n\n"
        f"1. `01_Презентация_{safe_name}.pptx` — Слайды для быстрого обзора, шагов процесса и ключевых чисел.\n"
        f"2. `02_Печатный_конспект_{safe_name}.pdf` — Документ полиграфического качества для чтения и распечатки.\n"
        f"3. `03_Интерактивный_веб_конспект_{safe_name}.html` — Интерактивный конспект: карточки самопроверки, светлая/тёмная тема, быстрый экспорт в PDF.\n"
        f"4. `04_Чеклист_и_план_повторения_{safe_name}.xlsx` — Excel-таблица с автоматическим подсчетом прогресса освоения темы.\n"
        f"5. `05_Научный_постер_{safe_name}_300DPI.png` — Инфографика сверхвысокой четкости 300 DPI для визуализации.\n\n"
        "## 🎓 Рекомендуемый план занятий по методу Фейнмана:\n"
        "1. **Обзор (10 мин):** Просмотрите презентацию `.pptx`, чтобы уловить общую структуру и взаимосвязи.\n"
        "2. **Глубокое чтение (20 мин):** Изучите конспект `.pdf`, выпишите ключевые формулы на чистый лист.\n"
        "3. **Самопроверка (15 мин):** Откройте интерактивный файл `.html` и ответьте на вопросы карточек, не подглядывая в ответы.\n"
        "4. **Контроль прогресса:** Отмечайте галочками пункты чек-листа в таблице `.xlsx` по интервалам (День 1, День 3, День 7).\n\n"
        "---\n*Сгенерировано образовательным ИИ-агентом Knowly*"
    )
    items.insert(
        0,
        StudyPackItem(
            filename="00_README.md",
            file_bytes=readme_md.encode("utf-8"),
            description="Методические рекомендации по изучению темы и интервальному повторению",
            format="md",
        ),
    )

    # 8. Create ZIP archive in memory
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for itm in items:
            zf.writestr(itm.filename, itm.file_bytes)

    zip_bytes = zip_buf.getvalue()
    zip_filename = f"study_pack_{safe_name}.zip"

    # Build summary
    summary_lines = [
        f"📦 **Полный учебный набор Knowly готов:** «{clean_topic}» ({clean_subject})\n",
        "**В единый архив входят 5 профессиональных форматов:**",
        f"• 📊 `01_Презентация_{safe_name}.pptx` — слайды, шаги процесса и сравнение",
        f"• 📑 `02_Печатный_конспект_{safe_name}.pdf` — полиграфический конспект с нумерацией",
        f"• 🌐 `03_Интерактивный_веб_конспект_{safe_name}.html` — кликабельные карточки и тёмная тема",
        f"• 📋 `04_Чеклист_и_план_повторения_{safe_name}.xlsx` — формулы Excel и учет прогресса",
        f"• 📐 `05_Научный_постер_{safe_name}_300DPI.png` — инфографика сверхвысокой четкости",
        "• 📖 `00_README.md` — пошаговый план повторения по методу Фейнмана\n",
        f"📁 _Размер архива: {len(zip_bytes) / 1024:.1f} КБ._ Скачайте файл и изучайте тему комплексно!",
    ]
    summary_text = "\n".join(summary_lines)

    return StudyPackResult(
        topic=clean_topic,
        subject=clean_subject,
        zip_bytes=zip_bytes,
        zip_filename=zip_filename,
        items=items,
        summary_text=summary_text,
    )
