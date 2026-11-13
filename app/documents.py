"""Bounded parsing and native DOCX/PPTX generation; no external Office viewer."""

import io
import json
import logging
import os
import stat
import subprocess
import time
import zipfile
from copy import deepcopy
from pathlib import Path
from uuid import UUID

import httpx
from fastapi import HTTPException

MIMES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
    "txt": "text/plain",
    "vtt": "text/vtt",
    "srt": "application/x-subrip",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
}
EXPORT_MIMES = {
    **MIMES,
    "markdown": "text/markdown; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
    "json": "application/json",
    "anki": "text/tab-separated-values; charset=utf-8",
    "tsv": "text/tab-separated-values; charset=utf-8",
}
MAX_BYTES = 10 * 1024 * 1024
STAGED_CLEANUP_PREFIX = "staged-original:"
STAGED_CLEANUP_DELAY = 3600
_log = logging.getLogger("knowly.documents")


def inspect_file(name, data):
    ext = name.rsplit(".", 1)[-1].lower()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Maximum file size is 10 MiB")
    if ext not in MIMES:
        raise HTTPException(415, "Supported: PDF, DOCX, PPTX, XLSX, TXT, VTT, SRT, PNG, JPEG")
    if ext in ("vtt", "srt") and len(data) > 1024 * 1024:
        raise HTTPException(413, "Caption file must be at most 1 MiB")
    if ext == "png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(415, "Invalid PNG signature")
    if ext in ("jpg", "jpeg") and not data.startswith(b"\xff\xd8\xff"):
        raise HTTPException(415, "Invalid JPEG signature")
    if ext == "pdf" and not data.startswith(b"%PDF-"):
        raise HTTPException(415, "Invalid PDF signature")
    if ext in ("docx", "pptx", "xlsx"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                infos = z.infolist()
                if len(infos) > 2000 or sum(f.file_size for f in infos) > 40 * 1024 * 1024:
                    raise ValueError("Archive too large")
                prefix = {
                    "docx": "word/document.xml",
                    "pptx": "ppt/presentation.xml",
                    "xlsx": "xl/workbook.xml",
                }[ext]
                if "[Content_Types].xml" not in z.namelist() or prefix not in z.namelist():
                    raise ValueError("Wrong OOXML type")
                names = set()
                for item in infos:
                    normalized = item.filename.casefold()
                    raw_name = getattr(item, "orig_filename", item.filename)
                    if (
                        normalized in names
                        or "\\" in raw_name
                        or "\\" in item.filename
                        or item.filename.startswith("/")
                        or raw_name.startswith("/")
                        or ".." in item.filename.split("/")
                        or any(ord(char) < 32 for char in item.filename)
                        or stat.S_ISLNK(item.external_attr >> 16)
                    ):
                        raise ValueError("Ambiguous or unsafe archive path")
                    names.add(normalized)
                if any("vbaproject" in f.filename.casefold() or f.flag_bits & 1 for f in infos):
                    raise ValueError("Macros/encryption unsupported")
                types = z.getinfo("[Content_Types].xml")
                if types.file_size > 1024 * 1024:
                    raise ValueError("Content types exceed limit")
                content_types = z.read(types).lower()
                if b"macroenabled" in content_types or b"vbaproject" in content_types:
                    raise ValueError("Macro content types unsupported")
        except (zipfile.BadZipFile, ValueError, UnicodeError, NotImplementedError):
            raise HTTPException(415, "Invalid or unsafe Office archive") from None
    return ext


def require_caption_rights(name, confirmed):
    if name.rsplit(".", 1)[-1].lower() in ("vtt", "srt") and confirmed is not True:
        raise HTTPException(403, {"code": "CAPTION_RIGHTS_CONFIRMATION_REQUIRED"})


def parse_isolated(name, data):
    import tempfile

    from app.local_process import clean_env, command

    ext = inspect_file(name, data)
    try:
        with tempfile.TemporaryDirectory(prefix="knowly-parser-") as directory:
            result = subprocess.run(
                command("parse_file.py", [ext], directory),
                input=data,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=15,
                check=True,
                cwd=directory,
                env=clean_env(),
            )
        if len(result.stdout) > 2 * 1024 * 1024:
            raise ValueError("Text too large")
        return validate_parsed(json.loads(result.stdout))
    except (subprocess.SubprocessError, ValueError):
        raise HTTPException(422, "File could not be parsed within resource limits") from None


def parse_bytes(ext, data):
    """Parse bounded documents and explicitly describe unprocessed content."""
    stream = io.BytesIO(data)
    pages, warnings, omitted_ranges = [], [], []

    def issue(code, location, detail):
        item = {"code": code, "location": location, "detail": detail}
        if item not in warnings:
            warnings.append(item)
            omitted_ranges.append(item.copy())

    if ext == "txt":
        pages = [{"title": "Text", "blocks": [{"type": "paragraph", "text": data.decode("utf-8")}]}]
    elif ext in ("vtt", "srt"):
        from app.captions import parse

        pages = parse(data, ext)
    elif ext == "docx":
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        document = Document(stream)
        blocks = []
        if any(
            not child.tag.endswith(("}p", "}tbl", "}sectPr"))
            for child in document.element.body.iterchildren()
        ):
            issue(
                "docx_unsupported_blocks",
                "Document",
                "Document contains unsupported embedded blocks.",
            )
        for item in document.iter_inner_content():
            if isinstance(item, Paragraph):
                if item.text:
                    blocks.append({"type": "paragraph", "text": item.text})
                if item._p.xpath(".//w:drawing | .//w:object | .//w:pict | .//w:ins | .//w:sdt"):
                    issue(
                        "docx_embedded_content",
                        "Document",
                        "Embedded images or objects were not read.",
                    )
            elif isinstance(item, Table):
                if len(item.rows) > 500:
                    issue(
                        "docx_rows_omitted",
                        "Document",
                        "Table rows after 500 were not read (limit: 500).",
                    )
                if any(len(row.cells) > 30 for row in item.rows[:500]):
                    issue(
                        "docx_columns_omitted",
                        "Document",
                        "Table columns after 30 were not read (limit: 30).",
                    )
                if item._tbl.xpath(".//w:tcPr/w:gridSpan | .//w:tcPr/w:vMerge"):
                    issue(
                        "docx_merged_cells",
                        "Document",
                        "Table contains merged cells; layout or repeated headers may be simplified.",
                    )
                bounded_rows = [[cell.text for cell in row.cells[:30]] for row in item.rows[:500]]
                blocks.append({"type": "table", "rows": bounded_rows})
                if item._tbl.xpath(
                    ".//w:tc/w:tbl | .//w:drawing | .//w:object | .//w:pict | .//w:ins | .//w:sdt"
                ):
                    issue(
                        "docx_embedded_content",
                        "Document",
                        "Nested tables, images or objects were not read.",
                    )
        for section in document.sections:
            for part in (section.header, section.footer):
                if (
                    any(p.text.strip() for p in part.paragraphs)
                    or part.tables
                    or part._element.xpath(".//w:drawing | .//w:object | .//w:pict")
                ):
                    issue(
                        "docx_header_footer", "Document", "Header or footer content was not read."
                    )
                    break
        # Footnotes and endnotes are separate OOXML parts, not part of the body.
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if any(
                name in archive.namelist() for name in ("word/footnotes.xml", "word/endnotes.xml")
            ):
                issue("docx_notes", "Document", "Footnotes or endnotes were not read.")
        pages = [{"title": "Document", "blocks": blocks}]
    elif ext == "pptx":
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE

        presentation = Presentation(stream)
        for i, slide in enumerate(presentation.slides):
            title = f"Slide {i + 1}"
            blocks = []

            def read_shapes(shapes, blocks=blocks, title=title):
                for shape in shapes:
                    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                        read_shapes(shape.shapes)
                    elif shape.has_table:
                        blocks.append(
                            {
                                "type": "table",
                                "rows": [
                                    [cell.text for cell in row.cells] for row in shape.table.rows
                                ],
                            }
                        )
                    elif shape.has_text_frame:
                        if shape.text:
                            blocks.append({"type": "paragraph", "text": shape.text})
                    elif shape.has_chart or shape.shape_type in (
                        MSO_SHAPE_TYPE.PICTURE,
                        MSO_SHAPE_TYPE.LINKED_PICTURE,
                        MSO_SHAPE_TYPE.DIAGRAM,
                        MSO_SHAPE_TYPE.IGX_GRAPHIC,
                        MSO_SHAPE_TYPE.EMBEDDED_OLE_OBJECT,
                        MSO_SHAPE_TYPE.LINKED_OLE_OBJECT,
                        MSO_SHAPE_TYPE.MEDIA,
                        MSO_SHAPE_TYPE.WEB_VIDEO,
                    ):
                        issue(
                            "pptx_embedded_content",
                            title,
                            "An image, chart or embedded object was not read.",
                        )

            read_shapes(slide.shapes)
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
                if slide.notes_slide.notes_text_frame.text.strip():
                    issue("pptx_notes", title, "Slide notes were not read.")
            pages.append({"title": title, "blocks": blocks})
    elif ext == "xlsx":
        from xml.etree.ElementTree import iterparse

        from openpyxl import load_workbook
        from openpyxl.utils.cell import column_index_from_string, coordinate_from_string

        # Read formulas as expressions; data_only=True can silently discard formulas
        # with no cached result. XML scan does not trust stale dimension metadata.
        workbook = load_workbook(stream, read_only=True, data_only=False)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if len(workbook.sheetnames) != len(workbook.worksheets):
                issue("xlsx_chartsheets", "Workbook", "Chart sheets were not read.")
            if len(workbook.worksheets) > 20:
                issue(
                    "xlsx_sheets_omitted",
                    "Workbook",
                    f"Sheets 21–{len(workbook.worksheets)} were not read (limit: 20).",
                )
            for sheet in workbook.worksheets[:20]:
                max_row, max_col = 0, 0
                with archive.open(sheet._worksheet_path) as xml:
                    for _, element in iterparse(xml, events=("end",)):
                        if element.tag.endswith("}c"):
                            coordinate = element.attrib.get("r")
                            has_content = any(
                                child.tag.endswith(("}v", "}f", "}is")) for child in element
                            )
                            if coordinate and has_content:
                                col, row = coordinate_from_string(coordinate)
                                max_row, max_col = (
                                    max(max_row, row),
                                    max(max_col, column_index_from_string(col)),
                                )
                            element.clear()
                        elif element.tag.endswith("}row"):
                            element.clear()
                        elif element.tag.endswith(
                            ("}drawing", "}legacyDrawing", "}oleObjects", "}controls")
                        ):
                            issue(
                                "xlsx_embedded_content",
                                sheet.title,
                                "Images, charts, comments or embedded objects were not read.",
                            )
                if max_row > 500:
                    issue(
                        "xlsx_rows_omitted",
                        sheet.title,
                        f"Rows 501–{max_row} were not read (limit: 500).",
                    )
                if max_col > 30:
                    issue(
                        "xlsx_columns_omitted",
                        sheet.title,
                        f"Columns after 30 through {max_col} were not read (limit: 30).",
                    )
                sheet.reset_dimensions()
                rows = []
                if max_row and max_col:
                    for row in sheet.iter_rows(max_row=min(max_row, 500), max_col=min(max_col, 30)):
                        if any(cell.data_type == "f" for cell in row):
                            issue(
                                "xlsx_formula_value",
                                sheet.title,
                                "Formulas are shown as expressions; calculated values were not read.",
                            )
                        values = [str(cell.value) if cell.value is not None else "" for cell in row]
                        while values and not values[-1]:
                            values.pop()
                        rows.append(values)
                pages.append({"title": sheet.title, "blocks": [{"type": "table", "rows": rows}]})
        workbook.close()
    elif ext == "pdf":
        from pypdf import PdfReader

        reader = PdfReader(stream)
        if reader.is_encrypted:
            raise ValueError("Encrypted PDF")
        if len(reader.pages) > 100:
            raise ValueError("Too many PDF pages")
        for i, page in enumerate(reader.pages):
            title = f"Page {i + 1}"
            text = page.extract_text() or ""
            has_images = bool(len(page.images))
            if has_images:
                issue("pdf_image_content", title, "Image content was not read; OCR may be needed.")
            elif not text.strip():
                content = page.get_contents()
                if content is not None and content.get_data().strip():
                    issue(
                        "pdf_page_no_text",
                        title,
                        "Page contains graphics or other content without extractable text.",
                    )
            pages.append({"title": title, "blocks": [{"type": "paragraph", "text": text}]})
    text = "\n".join(
        b.get("text", "")
        if b["type"] == "paragraph"
        else "\n".join(" | ".join(row) for row in b["rows"])
        for page in pages
        for b in page["blocks"]
    )
    if len(text) > 200000:
        raise ValueError("Extracted text exceeds limit")
    meaningful = any(
        b.get("text", "").strip()
        if b["type"] == "paragraph"
        else any(cell.strip() for row in b["rows"] for cell in row)
        for page in pages
        for b in page["blocks"]
    )
    for page in pages:
        page["coverage"] = {
            "status": "partial"
            if any(w["location"] == page["title"] for w in warnings)
            else "complete",
            "warnings": [w["code"] for w in warnings if w["location"] == page["title"]],
        }
    return {
        "kind": "slides" if ext == "pptx" else "document",
        "pages": pages,
        "text": text,
        "needs_ocr": not bool(meaningful),
        "fidelity": "semantic_text",
        "supports_fullscreen": True,
        "partial": bool(omitted_ranges),
        "warnings": warnings,
        "omitted_ranges": omitted_ranges,
    }


def validate_parsed(value):
    """Treat isolated parser output as untrusted, including its visible/text mapping."""
    try:
        if not isinstance(value, dict) or value.get("kind") not in ("document", "slides"):
            raise ValueError()
        if not isinstance(value.get("text"), str) or len(value["text"]) > 200000:
            raise ValueError()
        if type(value.get("needs_ocr")) is not bool:
            raise ValueError()
        pages = value.get("pages")
        if not isinstance(pages, list) or len(pages) > 100:
            raise ValueError()
        texts, block_count, total_chars, meaningful = [], 0, 0, False
        for page in pages:
            if not isinstance(page, dict) or not isinstance(page.get("title"), str):
                raise ValueError()
            if len(page["title"]) > 1000 or not isinstance(page.get("blocks"), list):
                raise ValueError()
            for block in page["blocks"]:
                block_count += 1
                if block_count > 10000 or not isinstance(block, dict):
                    raise ValueError()
                if block.get("type") == "paragraph":
                    text = block.get("text")
                    if not isinstance(text, str):
                        raise ValueError()
                    meaningful = meaningful or bool(text.strip())
                elif block.get("type") == "table":
                    rows = block.get("rows")
                    if not isinstance(rows, list) or len(rows) > 500:
                        raise ValueError()
                    if any(
                        not isinstance(row, list)
                        or len(row) > 100
                        or any(not isinstance(cell, str) for cell in row)
                        for row in rows
                    ):
                        raise ValueError()
                    text = "\n".join(" | ".join(row) for row in rows)
                    meaningful = meaningful or any(cell.strip() for row in rows for cell in row)
                else:
                    raise ValueError()
                total_chars += len(text)
                if total_chars > 200000:
                    raise ValueError()
                texts.append(text)
        text = "\n".join(texts)
        if text != value["text"] or value["needs_ocr"] != (not bool(meaningful)):
            raise ValueError()
        if value.get("fidelity") not in ("semantic_text", "ocr_text"):
            raise ValueError()
        if value.get("supports_fullscreen") is not True:
            raise ValueError()
        fields = {"partial", "warnings", "omitted_ranges"}
        if fields.intersection(value):
            if not fields.issubset(value) or type(value["partial"]) is not bool:
                raise ValueError()
            warnings, omitted = value["warnings"], value["omitted_ranges"]
            if (
                not isinstance(warnings, list)
                or not isinstance(omitted, list)
                or len(warnings) > 300
                or len(omitted) > 300
                or value["partial"] != bool(omitted)
            ):
                raise ValueError()
            for item in warnings + omitted:
                if not isinstance(item, dict) or set(item) != {"code", "location", "detail"}:
                    raise ValueError()
                if any(
                    not isinstance(item[key], str) or not 0 < len(item[key]) <= 1000 for key in item
                ):
                    raise ValueError()
                if len(item["code"]) > 80 or not all(
                    c.isascii() and (c.islower() or c.isdigit() or c == "_") for c in item["code"]
                ):
                    raise ValueError()
            if any(item not in warnings for item in omitted):
                raise ValueError()
            for page in pages:
                coverage = page.get("coverage")
                if not isinstance(coverage, dict) or set(coverage) != {"status", "warnings"}:
                    raise ValueError()
                codes = [item["code"] for item in warnings if item["location"] == page["title"]]
                if coverage["warnings"] != codes or coverage["status"] != (
                    "partial" if codes else "complete"
                ):
                    raise ValueError()
    except (ValueError, TypeError):
        raise HTTPException(422, "Invalid or inconsistent parser output") from None
    return value


def export_pack(pack, ext):
    target = io.BytesIO()
    if ext == "docx":
        from docx import Document

        d = Document()
        d.add_heading(pack.title, 0)
        d.add_paragraph(pack.summary)
        for slide in pack.slides:
            d.add_heading(slide.title, 1)
            for bullet in slide.bullets:
                d.add_paragraph(bullet, style="List Bullet")
        d.save(target)
        return target.getvalue()
    elif ext == "pptx":
        from pptx import Presentation

        p = Presentation()
        for item in pack.slides:
            slide = p.slides.add_slide(p.slide_layouts[1])
            slide.shapes.title.text = item.title
            frame = slide.placeholders[1].text_frame
            for i, bullet in enumerate(item.bullets):
                paragraph = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
                paragraph.text = bullet
        p.save(target)
        return target.getvalue()
    elif ext in ("markdown", "md"):
        lines = [f"# {pack.title}", "", pack.summary, ""]
        for slide in pack.slides:
            lines.append(f"## {slide.title}")
            for bullet in slide.bullets:
                lines.append(f"- {bullet}")
            lines.append("")
        drills = getattr(pack, "drills", None) or []
        if drills:
            lines.append("## Вопросы для самопроверки")
            lines.append("")
            for idx, drill in enumerate(drills, 1):
                lines.append(f"### Вопрос {idx}: {drill.question}")
                for opt_idx, opt in enumerate(drill.options, 1):
                    lines.append(f"{opt_idx}. {opt}")
                if getattr(drill, "explanation", None):
                    lines.append(f"\n> **Пояснение:** {drill.explanation}")
                lines.append("")
        return "\n".join(lines).encode("utf-8")
    elif ext == "json":
        return pack.model_dump_json(indent=2).encode("utf-8")
    elif ext in ("anki", "tsv"):
        lines = [
            "#separator:tab",
            "#html:false",
            "#tags column:3",
        ]
        # Concepts as cards
        for slide in pack.slides:
            front = f"{pack.title}: {slide.title}"
            back = "\n".join(f"• {b}" for b in slide.bullets)
            front_esc = front.replace("\t", " ").replace("\n", " ")
            back_esc = back.replace("\t", " ").replace("\n", "<br>")
            lines.append(f"{front_esc}\t{back_esc}\tKnowly::{pack.title} Concept")
        # Drills as quiz cards
        drills = getattr(pack, "drills", None) or []
        for drill in drills:
            front = drill.question
            opts = "\n".join(f"{i + 1}) {opt}" for i, opt in enumerate(drill.options))
            if opts:
                front += f"\n\nВарианты ответа:\n{opts}"
            correct_text = (
                drill.options[drill.answer_index]
                if 0 <= drill.answer_index < len(drill.options)
                else "Правильный ответ"
            )
            back = f"Ответ: {correct_text}"
            if getattr(drill, "explanation", None):
                back += f"\n\nПояснение: {drill.explanation}"
            front_esc = front.replace("\t", " ").replace("\n", "<br>")
            back_esc = back.replace("\t", " ").replace("\n", "<br>")
            lines.append(f"{front_esc}\t{back_esc}\tKnowly::{pack.title} Drill")
        return "\n".join(lines).encode("utf-8")
    else:
        raise HTTPException(422, "Choose docx, pptx, markdown, json, or anki")


def object_path(user, document, ext, generation=None):
    if ext not in MIMES:
        raise HTTPException(422, "Invalid document extension")
    # No user-supplied filename in a storage path.
    name = "original" if generation is None else "original-" + str(UUID(generation))
    return f"{UUID(user)}/{UUID(document)}/{name}.{ext}"


def storage_headers():
    key = os.getenv("SUPABASE_SECRET_KEY") or os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not os.getenv("SUPABASE_URL") or not key:
        raise HTTPException(503, "Supabase Storage not configured")
    headers = {"apikey": key}
    # Modern API keys are not JWTs. Only legacy service-role JWTs use Bearer.
    if not key.startswith("sb_secret_"):
        headers["Authorization"] = "Bearer " + key
    return headers


def original_generation(c, user, document):
    row = c.execute(
        "SELECT generation FROM document_originals WHERE user_id=? AND document_id=?",
        (user, document),
    ).fetchone()
    return row["generation"] if row else None


def activate_original(c, user, document, ext, generation):
    # Only the transaction that accepts an entity revision makes a staged blob live.
    UUID(generation)
    c.execute(
        "INSERT INTO document_originals(user_id,document_id,generation,kind) VALUES(?,?,?,?) "
        "ON CONFLICT(user_id,document_id) DO UPDATE SET generation=excluded.generation,kind=excluded.kind",
        (user, document, generation, ext),
    )


def reserve_staged_cleanup(c, user, document, ext, generation):
    """Persist cleanup before uploading; the caller owns the surrounding transaction."""
    from app.service import enqueue

    object_path(user, document, ext, generation)
    job = enqueue(
        c,
        user,
        "delete_original",
        {"document_id": document, "kind": ext, "generation": generation},
        STAGED_CLEANUP_PREFIX + generation,
    )
    c.execute(
        "UPDATE jobs SET available_at=? WHERE id=? AND user_id=? AND status='pending'",
        (time.time() + STAGED_CLEANUP_DELAY, job, user),
    )
    return job


def activate_staged_original(c, user, document, ext, generation, cleanup_job):
    """Claim the staging record and activate its object in the same transaction."""
    updated = c.execute(
        "UPDATE jobs SET status='cancelled',payload='{}' WHERE id=? AND user_id=? "
        "AND kind='delete_original' AND dedupe_key=? AND status='pending'",
        (cleanup_job, user, STAGED_CLEANUP_PREFIX + generation),
    )
    if updated.rowcount != 1:
        raise HTTPException(409, "Staged original expired; retry the operation")
    activate_original(c, user, document, ext, generation)


async def discard_staged_original(user, document, ext, generation):
    """Best effort now; a durable cleanup job remains if this fails or is interrupted."""
    try:
        await delete_original(user, document, ext, generation=generation)
    except Exception as error:
        _log.warning("staged_original_cleanup_failed type=%s", type(error).__name__)


async def store_original(user, document, ext, data, generation=None):
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Original exceeds size limit")
    path = object_path(user, document, ext, generation)
    url = os.getenv("SUPABASE_URL", "").rstrip("/")
    if storage_mode() == "supabase":
        headers = storage_headers()
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                async with client.stream(
                    "POST",
                    url + "/storage/v1/object/knowly-private/" + path,
                    content=data,
                    headers={
                        **headers,
                        "Content-Type": MIMES[ext],
                    },
                ) as response:
                    if response.status_code not in (200, 201):
                        raise HTTPException(502, "Supabase Storage upload failed")
        except httpx.HTTPError:
            raise HTTPException(502, "Supabase Storage unavailable") from None
    else:
        target = Path(os.getenv("KNOWLY_FILE_ROOT", "work/files")) / path
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.getenv("KNOWLY_ENCRYPTION_KEY"):
            from cryptography.fernet import Fernet

            data = b"KNOWLY1:" + Fernet(os.environ["KNOWLY_ENCRYPTION_KEY"].encode()).encrypt(data)
        if generation is None:
            target.write_bytes(data)
        else:
            # A generation is immutable even if an internal caller accidentally
            # retries with the same key and different bytes.
            with target.open("xb") as stream:
                stream.write(data)
        target.chmod(0o600)


async def original(user, document, ext):
    from app.db import db
    from app.http_client import ResponseTooLarge, UnexpectedContentEncoding, read_bounded

    # Old documents retain original.ext until a generation is explicitly activated.
    with db() as c:
        generation = original_generation(c, user, document)
    path = object_path(user, document, ext, generation)
    if storage_mode() == "supabase":
        url = os.getenv("SUPABASE_URL", "").rstrip("/")
        headers = storage_headers()
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                async with client.stream(
                    "GET",
                    url + "/storage/v1/object/authenticated/knowly-private/" + path,
                    headers={**headers, "Accept-Encoding": "identity"},
                ) as response:
                    if response.status_code != 200:
                        raise HTTPException(404, "Original not found")
                    return await read_bounded(response, MAX_BYTES)
        except (ResponseTooLarge, UnexpectedContentEncoding):
            raise HTTPException(502, "Invalid original from Storage") from None
        except httpx.HTTPError:
            raise HTTPException(502, "Supabase Storage unavailable") from None
    target = Path(os.getenv("KNOWLY_FILE_ROOT", "work/files")) / path
    if not target.exists():
        raise HTTPException(404, "Original not found")
    # Fernet adds a fixed envelope, PKCS7 padding and base64 encoding.
    local_limit = 8 + 4 * ((MAX_BYTES + 73 + 2) // 3)
    with target.open("rb") as stream:
        data = stream.read(local_limit + 1)
    if len(data) > local_limit:
        raise HTTPException(413, "Original exceeds size limit")
    if data.startswith(b"KNOWLY1:"):
        from cryptography.fernet import Fernet, InvalidToken

        try:
            data = Fernet(os.environ["KNOWLY_ENCRYPTION_KEY"].encode()).decrypt(data[8:])
        except (KeyError, ValueError, InvalidToken):
            raise HTTPException(503, "Local original cannot be decrypted") from None
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Original exceeds size limit")
    return data


def storage_mode():
    from app.runtime import node_role, require_network

    if node_role() == "device":
        return "local"
    value = os.getenv("KNOWLY_STORAGE", "local")
    if value not in ("local", "supabase"):
        raise HTTPException(503, "Invalid KNOWLY_STORAGE")
    if value == "supabase":
        require_network()
    return value


async def delete_original(user, document, ext, generation=None):
    from app.db import db

    # Never resolve an absent generation to the live pointer: legacy queued jobs
    # may predate a delete/recreate cycle. They can only erase their legacy key.
    if generation is not None:
        with db() as c:
            if (
                original_generation(c, user, document) == generation
                and c.execute(
                    "SELECT 1 FROM documents WHERE user_id=? AND id=?", (user, document)
                ).fetchone()
            ):
                return False
    path = object_path(user, document, ext, generation)
    if storage_mode() == "supabase":
        headers = storage_headers()
        async with httpx.AsyncClient(timeout=30) as client:
            async with client.stream(
                "DELETE",
                os.getenv("SUPABASE_URL", "").rstrip("/") + "/storage/v1/object/knowly-private",
                json={"prefixes": [path]},
                headers=headers,
            ) as response:
                if response.status_code not in (200, 204, 404):
                    raise HTTPException(502, "Original deletion failed")
    else:
        (Path(os.getenv("KNOWLY_FILE_ROOT", "work/files")) / path).unlink(missing_ok=True)
    if generation is not None:
        with db(write=True) as c:
            c.execute(
                "DELETE FROM document_originals WHERE user_id=? AND document_id=? AND generation=?",
                (user, document, generation),
            )
    return True


def merge_pdf_ocr(parsed, ocr, selected):
    """Add OCR only to selected textless pages, without declaring full coverage."""
    try:
        ocr = validate_parsed(ocr)
        if (
            parsed.get("partial") is not True
            or ocr.get("fidelity") != "ocr_text"
            or len(ocr["pages"]) != len(selected)
            or [page["title"] for page in ocr["pages"]] != [f"Page {number}" for number in selected]
        ):
            return parsed
        result = deepcopy(parsed)
        changed = False
        for number, page in zip(selected, ocr["pages"], strict=True):
            target = result["pages"][number - 1]
            blocks = page["blocks"]
            if (
                target["title"] != f"Page {number}"
                or any(block.get("text", "").strip() for block in target["blocks"])
                or not {"pdf_image_content", "pdf_page_no_text"}.intersection(
                    target["coverage"]["warnings"]
                )
                or len(blocks) != 1
                or blocks[0]["type"] != "paragraph"
            ):
                return parsed
            text = blocks[0]["text"]
            if not text.strip():
                continue
            target["blocks"] = [{"type": "paragraph", "text": text}]
            notice = {
                "code": "pdf_ocr_unverified",
                "location": target["title"],
                "detail": "Page contains OCR text; compare it with the original.",
            }
            result["warnings"].append(notice)
            result["omitted_ranges"].append(notice.copy())
            target["coverage"]["warnings"].append(notice["code"])
            changed = True
        if not changed:
            return parsed
        result["text"] = "\n".join(
            block["text"] for page in result["pages"] for block in page["blocks"]
        )
        result["needs_ocr"] = not bool(result["text"].strip())
        result["fidelity"] = "ocr_text"
        result["engine"] = "tesseract-local-mixed"
        return validate_parsed(result)
    except (HTTPException, IndexError, KeyError, TypeError, ValueError):
        # An invalid optional OCR result must not replace the native extraction.
        return parsed


async def parse_async(name, data):
    from app.local_process import run

    ext = inspect_file(name, data)
    endpoint = os.getenv("KNOWLY_PARSER_URL")
    if endpoint:
        from app.http_client import (
            ResponseTooLarge,
            UnexpectedContentEncoding,
            http_client,
            read_bounded,
        )
        from app.runtime import require_network

        require_network()
        token = os.getenv("KNOWLY_PARSER_TOKEN")
        if not token:
            raise HTTPException(503, "Parser authentication is not configured")
        try:
            async with http_client() as client:
                async with client.stream(
                    "POST",
                    endpoint.rstrip("/") + "/parse/" + ext,
                    content=data,
                    headers={
                        "X-Knowly-Parser-Token": token,
                        "Content-Type": "application/octet-stream",
                        "Accept-Encoding": "identity",
                    },
                    timeout=30,
                ) as response:
                    if response.status_code != 200:
                        raise HTTPException(422, "Isolated parser could not process the file")
                    data = await read_bounded(response, 4 * 1024 * 1024)
            return validate_parsed(json.loads(data))
        except (ResponseTooLarge, UnexpectedContentEncoding):
            raise HTTPException(422, "Invalid isolated parser response") from None
        except (httpx.HTTPError, ValueError):
            raise HTTPException(503, "Isolated parser unavailable; no local fallback") from None
    try:
        parsed = validate_parsed(json.loads(await run("parse_file.py", [ext], data, 15)))
    except ValueError:
        raise HTTPException(422, "Invalid parser output") from None
    if parsed["needs_ocr"] and ext in ("pdf", "png", "jpg", "jpeg"):
        from app.local_media import recognize

        try:
            return validate_parsed(await recognize(name, data))
        except HTTPException as error:
            if error.status_code != 503:
                raise
    elif (
        ext == "pdf" and parsed.get("partial") is True and os.getenv("KNOWLY_OCR_MIXED_PDF") == "1"
    ):
        # Only textless pages with a known omission qualify; never replace a
        # native text layer or exceed three OCR pages per request.
        selected = [
            number
            for number, page in enumerate(parsed["pages"], 1)
            if {"pdf_image_content", "pdf_page_no_text"}.intersection(page["coverage"]["warnings"])
            and not any(block.get("text", "").strip() for block in page["blocks"])
        ][:3]
        if selected:
            from app.local_media import recognize

            try:
                parsed = merge_pdf_ocr(
                    parsed, await recognize(name, data, pages=selected), selected
                )
            except HTTPException as error:
                if error.status_code not in (422, 503):
                    raise
    return parsed
