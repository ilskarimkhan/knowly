"""Bounded parsing and native DOCX/PPTX generation; no external Office viewer."""

import io
import json
import os
import stat
import subprocess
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
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
}
MAX_BYTES = 10 * 1024 * 1024


def inspect_file(name, data):
    ext = name.rsplit(".", 1)[-1].lower()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Maximum file size is 10 MiB")
    if ext not in MIMES:
        raise HTTPException(415, "Supported: PDF, DOCX, PPTX, XLSX, TXT, PNG, JPEG")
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
                    if (
                        normalized in names
                        or "\\" in item.filename
                        or item.filename.startswith("/")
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
        texts, block_count, total_chars = [], 0, 0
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
                else:
                    raise ValueError()
                total_chars += len(text)
                if total_chars > 200000:
                    raise ValueError()
                texts.append(text)
        text = "\n".join(texts)
        if text != value["text"] or value["needs_ocr"] != (not bool(text.strip())):
            raise ValueError()
        if value.get("fidelity") not in ("semantic_text", "ocr_text"):
            raise ValueError()
        if value.get("supports_fullscreen") is not True:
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


async def store_original(user, document, ext, data, generation=None):
    path = object_path(user, document, ext, generation)
    url = os.getenv("SUPABASE_URL", "").rstrip("/")
    if storage_mode() == "supabase":
        headers = storage_headers()
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                r = await client.post(
                    url + "/storage/v1/object/knowly-private/" + path,
                    content=data,
                    headers={
                        **headers,
                        "Content-Type": MIMES[ext],
                    },
                )
            if r.status_code not in (200, 201):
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

    # Old documents retain original.ext until a generation is explicitly activated.
    with db() as c:
        generation = original_generation(c, user, document)
    path = object_path(user, document, ext, generation)
    if storage_mode() == "supabase":
        url = os.getenv("SUPABASE_URL", "").rstrip("/")
        headers = storage_headers()
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                r = await client.get(
                    url + "/storage/v1/object/authenticated/knowly-private/" + path,
                    headers=headers,
                )
            if r.status_code != 200:
                raise HTTPException(404, "Original not found")
            return r.content
        except httpx.HTTPError:
            raise HTTPException(502, "Supabase Storage unavailable") from None
    target = Path(os.getenv("KNOWLY_FILE_ROOT", "work/files")) / path
    if not target.exists():
        raise HTTPException(404, "Original not found")
    data = target.read_bytes()
    if data.startswith(b"KNOWLY1:"):
        from cryptography.fernet import Fernet, InvalidToken

        try:
            return Fernet(os.environ["KNOWLY_ENCRYPTION_KEY"].encode()).decrypt(data[8:])
        except (KeyError, ValueError, InvalidToken):
            raise HTTPException(503, "Local original cannot be decrypted") from None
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
            response = await client.request(
                "DELETE",
                os.getenv("SUPABASE_URL", "").rstrip("/") + "/storage/v1/object/knowly-private",
                json={"prefixes": [path]},
                headers=headers,
            )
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


async def parse_async(name, data):
    from app.local_process import run

    ext = inspect_file(name, data)
    endpoint = os.getenv("KNOWLY_PARSER_URL")
    if endpoint:
        from app.http_client import http_client
        from app.runtime import require_network

        require_network()
        token = os.getenv("KNOWLY_PARSER_TOKEN")
        if not token:
            raise HTTPException(503, "Parser authentication is not configured")
        try:
            async with http_client() as client:
                response = await client.post(
                    endpoint.rstrip("/") + "/parse/" + ext,
                    content=data,
                    headers={
                        "X-Knowly-Parser-Token": token,
                        "Content-Type": "application/octet-stream",
                    },
                    timeout=30,
                )
            if response.status_code != 200 or len(response.content) > 4 * 1024 * 1024:
                raise HTTPException(422, "Isolated parser could not process the file")
            return validate_parsed(response.json())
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
    return parsed
