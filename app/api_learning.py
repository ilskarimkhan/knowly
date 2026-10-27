import json
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import Field

from app.db import changed, db, revision
from app.documents import (
    MAX_BYTES,
    MIMES,
    delete_original,
    export_pack,
    original,
    parse_async,
    store_original,
)
from app.knowledge import embedding_configured
from app.models import Model, Provider, StudyPack
from app.security import owner, scrub
from app.service import (
    enqueue,
    owned_task,
)

router = APIRouter()


class DocumentExtractionRequest(Model):
    request_id: str = Field(min_length=1, max_length=200)
    provider: Provider = "auto"


@router.post("/api/documents/{document_id}/extract/next")
async def document_extract_next(
    document_id: str, body: DocumentExtractionRequest, user=Depends(owner)
):
    """Extract the next text range; scanned ranges are not a recall guarantee."""
    from app.continuation_agent import extract_next

    return await extract_next(user, document_id, body)


@router.post("/api/documents", status_code=201)
async def upload_document(file: UploadFile = File(...), user=Depends(owner)):
    from app.limits import parse_attempt

    parse_attempt(user)
    data = await file.read(MAX_BYTES + 1)
    name = (file.filename or "document").replace("\\", "/").split("/")[-1][:200]
    parsed = await parse_async(name, data)
    if parsed["needs_ocr"]:
        raise HTTPException(422, {"code": "OCR_REQUIRED", "fields": ["file"]})
    ident = str(uuid4())
    ext = name.rsplit(".", 1)[-1].lower()
    await store_original(user, ident, ext, data)
    try:
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (
                    ident,
                    user,
                    name,
                    ext,
                    json.dumps({k: v for k, v in parsed.items() if k != "text"}),
                    scrub(parsed["text"]),
                ),
            )
            from app.limits import register_document

            register_document(c, user, ident, len(data))
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                (user, ident),
            )
            for i in range(0, len(parsed["text"]), 1500):
                c.execute(
                    "INSERT INTO chunks VALUES(?,?,?,?,?)",
                    (str(uuid4()), user, ident, i // 1500, scrub(parsed["text"][i : i + 1700])),
                )
            changed(c, user, "document.created", ident)
            if embedding_configured():
                enqueue(c, user, "embed", {"document_id": ident}, "embed:" + ident)
    except BaseException:
        await delete_original(user, ident, ext)
        raise
    from app.document_coverage import summary

    return {
        "id": ident,
        "preview_url": f"/api/documents/{ident}/preview",
        "requires_bearer": True,
        **summary(parsed),
    }


@router.post("/api/documents/{document_id}/index", status_code=202)
async def index_document(document_id: str, user=Depends(owner)):
    from app.knowledge import embedding_profile

    profile = embedding_profile(user)
    if not profile:
        raise HTTPException(503, "Configure an embedding model first")
    with db(write=True) as c:
        if not c.execute(
            "SELECT 1 FROM documents WHERE id=? AND user_id=?", (document_id, user)
        ).fetchone():
            raise HTTPException(404, "Document not found")
        ident = enqueue(
            c,
            user,
            "embed",
            {"document_id": document_id},
            "embed:" + document_id + ":" + profile[1],
        )
    return {"job_id": ident}


@router.get("/api/documents/{document_id}/preview")
async def document_preview(document_id: str, user=Depends(owner)):
    with db() as c:
        row = c.execute(
            "SELECT preview FROM documents WHERE id=? AND user_id=?", (document_id, user)
        ).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    return json.loads(row["preview"])


@router.get("/api/documents")
async def list_documents(user=Depends(owner)):
    with db() as c:
        rows = c.execute(
            "SELECT id,name,kind FROM documents WHERE user_id=? ORDER BY id LIMIT 500", (user,)
        ).fetchall()
    return [dict(r) for r in rows]


@router.get("/api/documents/{document_id}/viewer")
async def viewer(document_id: str, user=Depends(owner)):
    from fastapi.responses import HTMLResponse

    from app.viewer import render

    return HTMLResponse(
        render(await document_preview(document_id, user)),
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )


class DocumentPermission(Model):
    ai_allowed: bool


@router.put("/api/documents/{document_id}/permissions")
async def document_permission(document_id: str, body: DocumentPermission, user=Depends(owner)):
    from app.db import revision

    with db(write=True) as c:
        revision(c, user)
        if (
            body.ai_allowed
            and c.execute(
                "SELECT 1 FROM origin_tombstones WHERE user_id=? AND origin_kind='document' AND origin_id=?",
                (user, document_id),
            ).fetchone()
        ):
            raise HTTPException(
                409,
                {
                    "code": "DOCUMENT_ID_RETIRED",
                    "message": "Upload restored material as a new document before allowing AI",
                },
            )
        if not c.execute(
            "SELECT 1 FROM documents WHERE user_id=? AND id=?", (user, document_id)
        ).fetchone():
            raise HTTPException(404, "Document not found")
        c.execute(
            "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,?) ON CONFLICT(document_id) DO UPDATE SET ai_allowed=excluded.ai_allowed",
            (user, document_id, int(body.ai_allowed)),
        )
        changed(c, user, "document.permissions", document_id)
    return {"ai_allowed": body.ai_allowed}


@router.delete("/api/documents/{document_id}")
async def delete_document(document_id: str, user=Depends(owner)):
    from app.db import revision
    from app.documents import original_generation
    from app.sync import apply_data

    with db(write=True) as c:
        revision(c, user)
        row = c.execute(
            "SELECT kind FROM documents WHERE user_id=? AND id=?", (user, document_id)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Document not found")
        generation = original_generation(c, user, document_id)
        apply_data(c, user, "document", document_id, {}, True)
        c.execute(
            "DELETE FROM document_policy WHERE user_id=? AND document_id=?", (user, document_id)
        )
        changed(c, user, "document.deleted", document_id)
        enqueue(
            c,
            user,
            "delete_original",
            {"document_id": document_id, "kind": row["kind"], "generation": generation},
            "delete-original:" + document_id + ":" + str(generation),
        )
    return {"status": "deleted", "original_cleanup": "queued"}


@router.get("/api/documents/{document_id}/download")
async def download(document_id: str, user=Depends(owner)):
    with db() as c:
        row = c.execute(
            "SELECT kind FROM documents WHERE id=? AND user_id=?", (document_id, user)
        ).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    data = await original(user, document_id, row["kind"])
    return Response(
        data,
        media_type=MIMES[row["kind"]],
        headers={
            "Content-Disposition": f'attachment; filename="knowly-{document_id}.{row["kind"]}"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/api/knowledge/search")
async def search(q: str = Query(min_length=2, max_length=200), user=Depends(owner)):
    from app.knowledge import retrieve

    return await retrieve(user, q)


class Generate(Model):
    provider: Provider = "auto"


@router.post("/api/study-station/{task_id}/generate", status_code=202)
async def generate(task_id: str, body: Generate, user=Depends(owner)):
    with db(write=True) as c:
        owned_task(c, user, task_id)
        ident = enqueue(
            c,
            user,
            "study",
            {"task_id": task_id, "provider": body.provider},
            "study:" + task_id + ":" + str(revision(c, user)),
        )
    return {"job_id": ident}


@router.get("/api/study-station/{task_id}")
async def station(task_id: str, user=Depends(owner)):
    from app.tasks import view

    with db() as c:
        task = view(c, user, task_id)
        row = c.execute(
            "SELECT id,content FROM resources WHERE task_id=? AND user_id=?", (task_id, user)
        ).fetchone()
    if not row:
        return {"status": "pending"}
    content = json.loads(row["content"])
    for d in content["drills"]:
        d.pop("answer_index", None)
        d.pop("explanation", None)
    return {
        "status": "ready",
        "resource_id": row["id"],
        "content": content,
        "stale": task["study_materials_may_be_outdated"],
    }


class DrillAnswer(Model):
    question_id: str
    answer_index: int = Field(ge=0)
    request_id: str = Field(min_length=1, max_length=200)


@router.post("/api/study-station/{task_id}/submit-drill")
async def answer(task_id: str, body: DrillAnswer, user=Depends(owner)):
    with db(write=True) as c:
        row = c.execute(
            "SELECT id,content FROM resources WHERE user_id=? AND task_id=?", (user, task_id)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Resource not found")
        questions = json.loads(row["content"])["drills"]
        question = next((q for q in questions if q["id"] == body.question_id), None)
        if not question or body.answer_index >= len(question["options"]):
            raise HTTPException(422, "Invalid question or answer")
        old = c.execute(
            "SELECT * FROM attempts WHERE user_id=? AND request_id=?", (user, body.request_id)
        ).fetchone()
        if old and (old["resource_id"] != row["id"] or old["question_id"] != body.question_id):
            raise HTTPException(409, "Request id already used")
        correct = bool(old["correct"]) if old else body.answer_index == question["answer_index"]
        if not old:
            c.execute(
                "INSERT INTO attempts VALUES(?,?,?,?,?,?,?)",
                (
                    str(uuid4()),
                    user,
                    row["id"],
                    body.question_id,
                    body.request_id,
                    int(correct),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            changed(c, user, "drill.answered", task_id)
    return {
        "correct": correct,
        "explanation": question["explanation"],
        "review_recommended": not correct,
    }


@router.get("/api/study-station/{task_id}/export/{format}")
async def export(task_id: str, format: Literal["docx", "pptx"], user=Depends(owner)):
    with db() as c:
        row = c.execute(
            "SELECT content FROM resources WHERE task_id=? AND user_id=?", (task_id, user)
        ).fetchone()
    if not row:
        raise HTTPException(404, "Resource not found")
    pack = StudyPack.model_validate_json(row["content"])
    data = export_pack(pack, format)
    return Response(
        data,
        media_type=MIMES[format],
        headers={"Content-Disposition": f'attachment; filename="knowly-study.{format}"'},
    )
