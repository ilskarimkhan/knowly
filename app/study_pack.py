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
import os
import zipfile
from dataclasses import dataclass, field
from typing import Any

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
    *,
    user_files: list[str] | None = None,
    language: str = "ru",
) -> StudyPackResult:
    """Builds a complete, cross-format educational package (PPTX, PDF, HTML, DOCX, XLSX, PNG) sharing one MediaBundle."""
    from app.document_export import export_docx
    from app.handbook_i18n import detect_document_language

    clean_topic = topic.strip()
    clean_subject = subject.strip() or "Общее"
    eff_lang = language or detect_document_language(clean_topic)
    safe_name = translit(clean_topic)

    _log.info("Generating full study pack bundle for topic '%s' (%s)", clean_topic, clean_subject)

    # 1. Fetch or generate comprehensive study notes
    deep_notes = (
        None
        if os.getenv("KNOWLY_OFFLINE") == "1"
        else await generate_deep_study_notes(clean_topic, subject=clean_subject, timeout=8.0)
    )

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
                    "a": "В практическом анализе, исследовательских задачах и при подготовке к экзаменам.",
                },
            ],
            "flashcards": [],
            "formulas": [],
        }

    # 1b. Shared Media & Asset Orchestrator pass (runs ONCE across PPTX, PDF, HTML, and DOCX)
    shared_visuals: list[dict[str, Any]] = []
    if user_files:
        try:
            from app.visual_orchestrator import extract_user_assets

            for ua in extract_user_assets(user_files)[:3]:
                if ua.get("png_bytes"):
                    shared_visuals.append(
                        {
                            "png_bytes": ua["png_bytes"],
                            "caption": ua.get("caption")
                            or f"Материал из файла {ua.get('origin_file', '')}",
                            "attribution": f"Файл пользователя: {ua.get('origin_file', 'doc')}",
                        }
                    )
        except Exception as exc:
            _log.debug("StudyPack user_files asset extraction skipped: %s", exc)

    shared_videos: list[dict[str, str]] = []
    shared_sources: list[dict[str, str]] = []
    if os.getenv("KNOWLY_OFFLINE") != "1":
        try:
            from app.media_orchestrator import resolve_media_bundle

            bundle = await resolve_media_bundle(
                clean_topic,
                subject=clean_subject,
                language=eff_lang,
                image_count=2,
                video_count=3,
                web_count=3,
            )
            for img in bundle.images[:2]:
                if img.png_bytes:
                    shared_visuals.append(
                        {
                            "png_bytes": img.png_bytes,
                            "caption": f"{img.title[:70]} · {img.attribution}",
                            "attribution": img.attribution,
                        }
                    )
            shared_videos = [
                {
                    "title": v.title,
                    "url": v.url,
                    "channel": v.channel,
                    "duration": v.duration_text,
                }
                for v in bundle.videos[:3]
            ]
            shared_sources = [
                {
                    "title": s.title,
                    "url": s.url,
                    "domain": s.domain,
                }
                for s in bundle.web_sources[:4]
            ]
        except Exception as exc:
            _log.debug("StudyPack shared MediaBundle skipped: %s", exc)

    if shared_visuals:
        notes_data["visuals"] = shared_visuals
        notes_data["web_image_bytes"] = shared_visuals[0]["png_bytes"]
        notes_data["web_image_caption"] = shared_visuals[0].get("caption", "")
    if shared_videos:
        notes_data["videos"] = shared_videos
    if shared_sources:
        notes_data["web_sources"] = shared_sources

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
            description="300 DPI научный 4-панельный постер с графиками, схемами и формулами",
            format="png",
        )
    )

    # 3. Presentation (.pptx) — reuses shared_visuals & shared_videos without extra network hits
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
                description="PowerPoint презентация 16:9 с визуалами, сравнением, метриками и видеоресурсами",
                format="pptx",
            )
        )

    # 4. Printable PDF (.pdf)
    try:
        pdf_bytes = export_pdf(
            notes_data,
            notes_data.get("web_image_bytes") or poster_bytes,
        )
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

    # 5. Interactive HTML (.html) — includes verified raster visuals, clickable videos & sources
    try:
        svg_diagram = generate_infographic_svg(clean_topic, clean_subject)
        html_bytes = export_html(notes_data, svg_diagram)
        items.append(
            StudyPackItem(
                filename=f"03_Интерактивный_веб_конспект_{safe_name}.html",
                file_bytes=html_bytes,
                description="Интерактивный веб-конспект с переключением темы 🌓, карточками, видео и источниками",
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

    # 7. Editable Word document (.docx)
    try:
        docx_bytes = export_docx(notes_data, poster_bytes)
        if docx_bytes:
            items.append(
                StudyPackItem(
                    filename=f"06_Документ_Word_{safe_name}.docx",
                    file_bytes=docx_bytes,
                    description="Редактируемый документ Word (.docx) с иллюстрациями, таблицей вопросов и ссылками",
                    format="docx",
                )
            )
    except Exception as exc:
        _log.warning("DOCX generation failed: %s", exc)

    # 8. README.md (Feynman Technique + shared videos & sources)
    extra_refs = ""
    if shared_videos:
        extra_refs += (
            "\n## 🎬 Рекомендуемые видеоуроки:\n"
            + "\n".join(f"- [{v['title']}]({v['url']}) — *{v['channel']}*" for v in shared_videos)
            + "\n"
        )
    if shared_sources:
        extra_refs += (
            "\n## 🔗 Проверенные источники:\n"
            + "\n".join(f"- [{s['title']}]({s['url']}) — `{s['domain']}`" for s in shared_sources)
            + "\n"
        )

    readme_md = (
        f"# Учебный комплект Knowly: {clean_topic}\n\n"
        f"**Предмет:** {clean_subject}  \n"
        f"**Материал:** {notes_data.get('title', clean_topic)}  \n\n"
        "## Состав учебного комплекта (6 форматов в одном архиве):\n\n"
        f"1. `01_Презентация_{safe_name}.pptx` — Слайды 16:9 для обзора, этапов, графиков и видеоуроков.\n"
        f"2. `02_Печатный_конспект_{safe_name}.pdf` — Документ полиграфического качества для чтения и распечатки.\n"
        f"3. `03_Интерактивный_веб_конспект_{safe_name}.html` — Интерактивный конспект: карточки самопроверки, светлая/тёмная тема, видео и источники.\n"
        f"4. `04_Чеклист_и_план_повторения_{safe_name}.xlsx` — Excel-таблица с автоматическим подсчетом прогресса освоения темы.\n"
        f"5. `05_Научный_постер_{safe_name}_300DPI.png` — Инфографика сверхвысокой четкости 300 DPI для визуализации.\n"
        f"6. `06_Документ_Word_{safe_name}.docx` — Редактируемый конспект Word для заметок и доработки.\n\n"
        "## 🎓 Рекомендуемый план занятий по методу Фейнмана:\n"
        "1. **Обзор (10 мин):** Просмотрите презентацию `.pptx`, чтобы уловить общую структуру и взаимосвязи.\n"
        "2. **Глубокое чтение (20 мин):** Изучите конспект `.pdf` или `.docx`, выпишите ключевые понятия.\n"
        "3. **Самопроверка (15 мин):** Откройте интерактивный файл `.html` и ответьте на вопросы карточек, не подглядывая в ответы.\n"
        "4. **Контроль прогресса:** Отмечайте галочками пункты чек-листа в таблице `.xlsx` по интервалам (День 1, День 3, День 7).\n"
        f"{extra_refs}\n---\n*Сгенерировано образовательным ИИ-агентом Knowly*"
    )
    items.insert(
        0,
        StudyPackItem(
            filename="00_README.md",
            file_bytes=readme_md.encode("utf-8"),
            description="Методические рекомендации, видеоуроки и ссылки на источники",
            format="md",
        ),
    )

    # 9. Create ZIP archive in memory
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for itm in items:
            zf.writestr(itm.filename, itm.file_bytes)

    zip_bytes = zip_buf.getvalue()
    zip_filename = f"study_pack_{safe_name}.zip"

    # Build summary
    summary_lines = [
        f"📦 **Полный учебный набор Knowly готов:** «{clean_topic}» ({clean_subject})\n",
        "**В единый архив входят 6 профессиональных форматов:**",
        f"• 📊 `01_Презентация_{safe_name}.pptx` — слайды 16:9, схемы и видео",
        f"• 📑 `02_Печатный_конспект_{safe_name}.pdf` — полиграфический конспект с нумерацией",
        f"• 🌐 `03_Интерактивный_веб_конспект_{safe_name}.html` — карточки, тёмная тема и источники",
        f"• 📋 `04_Чеклист_и_план_повторения_{safe_name}.xlsx` — формулы Excel и учет прогресса",
        f"• 📐 `05_Научный_постер_{safe_name}_300DPI.png` — инфографика 300 DPI",
        f"• 📝 `06_Документ_Word_{safe_name}.docx` — редактируемый документ Word",
        "• 📖 `00_README.md` — план повторения по методу Фейнмана\n",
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
