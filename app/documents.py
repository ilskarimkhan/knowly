"""Bounded parsing and native DOCX/PPTX generation; no external Office viewer."""

import io
import json
import os
import subprocess
import sys
import zipfile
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
}
MAX_BYTES = 10 * 1024 * 1024


def inspect_file(name, data):
    ext = name.rsplit(".", 1)[-1].lower()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Maximum file size is 10 MiB")
    if ext not in MIMES:
        raise HTTPException(415, "Supported: PDF, DOCX, PPTX, XLSX, TXT")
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
                if any("vbaProject" in f.filename or f.flag_bits & 1 for f in infos):
                    raise ValueError("Macros/encryption unsupported")
        except (zipfile.BadZipFile, ValueError):
            raise HTTPException(415, "Invalid or unsafe Office archive") from None
    return ext


def parse_isolated(name, data):
    ext = inspect_file(name, data)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "app.parse_file", ext],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15,
            check=True,
        )
        if len(result.stdout) > 2 * 1024 * 1024:
            raise ValueError("Text too large")
        return json.loads(result.stdout)
    except (subprocess.SubprocessError, ValueError):
        raise HTTPException(422, "File could not be parsed within resource limits") from None


def parse_bytes(ext, data):
    """Called only in the bounded subprocess (also useful in isolated parser tests)."""
    stream = io.BytesIO(data)
    pages = []
    if ext == "txt":
        pages = [{"title": "Text", "blocks": [{"type": "paragraph", "text": data.decode("utf-8")}]}]
    elif ext == "docx":
        from docx import Document

        document = Document(stream)
        blocks = [{"type": "paragraph", "text": p.text} for p in document.paragraphs if p.text]
        blocks += [
            {"type": "table", "rows": [[cell.text for cell in row.cells] for row in table.rows]}
            for table in document.tables
        ]
        pages = [{"title": "Document", "blocks": blocks}]
    elif ext == "pptx":
        from pptx import Presentation

        presentation = Presentation(stream)
        for i, slide in enumerate(presentation.slides):
            blocks = [
                {"type": "paragraph", "text": shape.text}
                for shape in slide.shapes
                if shape.has_text_frame
            ]
            pages.append({"title": f"Slide {i + 1}", "blocks": blocks})
    elif ext == "xlsx":
        from openpyxl import load_workbook

        workbook = load_workbook(stream, read_only=True, data_only=True)
        for sheet in workbook.worksheets[:20]:
            rows = [
                [str(v) if v is not None else "" for v in row]
                for row in sheet.iter_rows(
                    max_row=min(sheet.max_row or 0, 500),
                    max_col=min(sheet.max_column or 0, 30),
                    values_only=True,
                )
            ]
            pages.append({"title": sheet.title, "blocks": [{"type": "table", "rows": rows}]})
    elif ext == "pdf":
        from pypdf import PdfReader

        reader = PdfReader(stream)
        if reader.is_encrypted:
            raise ValueError("Encrypted PDF")
        if len(reader.pages) > 100:
            raise ValueError("Too many PDF pages")
        pages = [
            {
                "title": f"Page {i + 1}",
                "blocks": [{"type": "paragraph", "text": page.extract_text() or ""}],
            }
            for i, page in enumerate(reader.pages)
        ]
    text = "\n".join(
        b.get("text", "")
        if b["type"] == "paragraph"
        else "\n".join(" | ".join(row) for row in b["rows"])
        for page in pages
        for b in page["blocks"]
    )
    if len(text) > 200000:
        raise ValueError("Extracted text exceeds limit")
    return {
        "kind": "slides" if ext == "pptx" else "document",
        "pages": pages,
        "text": text,
        "needs_ocr": not bool(text.strip()),
        "fidelity": "semantic_text",
        "supports_fullscreen": True,
    }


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
    else:
        raise HTTPException(422, "Choose docx or pptx")
    return target.getvalue()


def object_path(user, document, ext):
    # No user-supplied filename in a storage path.
    return f"{UUID(user)}/{UUID(document)}/original.{ext}"


async def store_original(user, document, ext, data):
    path = object_path(user, document, ext)
    url = os.getenv("SUPABASE_URL", "").rstrip("/")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if os.getenv("KNOWLY_STORAGE", "local") == "supabase":
        if not url or not key:
            raise HTTPException(503, "Supabase Storage not configured")
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                r = await client.post(
                    url + "/storage/v1/object/knowly-private/" + path,
                    content=data,
                    headers={
                        "Authorization": f"Bearer {key}",
                        "apikey": key,
                        "Content-Type": MIMES[ext],
                    },
                )
            if r.status_code not in (200, 201):
                raise HTTPException(502, "Supabase Storage upload failed")
        except httpx.HTTPError:
            raise HTTPException(502, "Supabase Storage unavailable") from None
    else:
        target = Path(os.getenv("KNOWLY_FILE_ROOT", "work/files")) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


async def original(user, document, ext):
    path = object_path(user, document, ext)
    if os.getenv("KNOWLY_STORAGE", "local") == "supabase":
        url = os.getenv("SUPABASE_URL", "").rstrip("/")
        key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                r = await client.get(
                    url + "/storage/v1/object/authenticated/knowly-private/" + path,
                    headers={"Authorization": f"Bearer {key}", "apikey": key},
                )
            if r.status_code != 200:
                raise HTTPException(404, "Original not found")
            return r.content
        except httpx.HTTPError:
            raise HTTPException(502, "Supabase Storage unavailable") from None
    target = Path(os.getenv("KNOWLY_FILE_ROOT", "work/files")) / path
    if not target.exists():
        raise HTTPException(404, "Original not found")
    return target.read_bytes()


async def parse_async(name, data):
    """Poll a resource-limited subprocess without blocking the API or using threads."""
    import asyncio
    import tempfile
    import time

    ext = inspect_file(name, data)
    root = Path("work")
    root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as directory:
        input_path = Path(directory) / "input"
        output_path = Path(directory) / "output"
        input_path.write_bytes(data)
        with input_path.open("rb") as stdin, output_path.open("wb") as stdout:
            process = subprocess.Popen(
                [sys.executable, "-m", "app.parse_file", ext],
                stdin=stdin,
                stdout=stdout,
                stderr=subprocess.DEVNULL,
            )
            deadline = time.monotonic() + 15
            try:
                while process.poll() is None:
                    if time.monotonic() > deadline:
                        raise HTTPException(422, "Parser time limit exceeded")
                    await asyncio.sleep(0.05)
                if process.returncode != 0:
                    raise HTTPException(422, "File could not be parsed within resource limits")
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
        if output_path.stat().st_size > 2 * 1024 * 1024:
            raise HTTPException(422, "Extracted text exceeds limit")
        try:
            return json.loads(output_path.read_text())
        except ValueError:
            raise HTTPException(422, "Invalid parser output") from None
