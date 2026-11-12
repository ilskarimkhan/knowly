import asyncio
import hashlib
import hmac
import json
import time
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import Field, StrictInt

from app.db import changed, db, revision
from app.document_qa import DocumentQuestion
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
from app.models import Model, Provider
from app.security import owner, scrub
from app.service import (
    enqueue,
    owned_task,
)

router = APIRouter()


class DocumentExtractionRequest(Model):
    request_id: str = Field(min_length=1, max_length=200)
    provider: Provider = "auto"


@router.post("/api/documents/{document_id}/ask")
async def document_ask(document_id: UUID, body: DocumentQuestion, user=Depends(owner)):
    from app.document_qa import answer

    return JSONResponse(
        await answer(user, str(document_id), body), headers={"Cache-Control": "private, no-store"}
    )


@router.post("/api/documents/{document_id}/excerpts")
async def document_excerpts(document_id: UUID, body: DocumentQuestion, user=Depends(owner)):
    from app.document_qa import excerpts

    return JSONResponse(
        await excerpts(user, str(document_id), body), headers={"Cache-Control": "private, no-store"}
    )


@router.post("/api/documents/{document_id}/extract/next")
async def document_extract_next(
    document_id: str, body: DocumentExtractionRequest, user=Depends(owner)
):
    """Extract the next text range; scanned ranges are not a recall guarantee."""
    from app.continuation_agent import extract_next

    return await extract_next(user, document_id, body)


@router.post("/api/documents", status_code=201)
async def upload_document(
    file: UploadFile = File(...), confirmed_caption_rights: bool = Form(False), user=Depends(owner)
):
    from app.documents import require_caption_rights
    from app.limits import parse_attempt

    name = (file.filename or "document").replace("\\", "/").split("/")[-1][:200]
    require_caption_rights(name, confirmed_caption_rights)
    parse_attempt(user)
    data = await file.read(MAX_BYTES + 1)
    parsed = await parse_async(name, data)
    if name.rsplit(".", 1)[-1].lower() in ("vtt", "srt"):
        parsed["caption_rights_confirmed"] = True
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


@router.get("/api/knowledge/fragments/{chunk_id}")
async def knowledge_fragment(
    chunk_id: str, fingerprint: str = Query(pattern=r"^[0-9a-f]{64}$"), user=Depends(owner)
):
    """Reopen the exact retrieved input, not a claim-level citation."""
    from app.knowledge import fragment_fingerprint
    from app.privacy import active
    from app.provenance import document_origin, require

    def read():
        with db(read_only=True) as c:
            active(c, user)
            row = c.execute(
                "SELECT c.id,c.document_id,c.ordinal,c.text,d.name FROM chunks c JOIN documents d ON d.id=c.document_id AND d.user_id=c.user_id WHERE c.user_id=? AND c.id=?",
                (user, chunk_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Fragment not found")
            require(c, user, [document_origin(row["document_id"])])
            actual = fragment_fingerprint(row["document_id"], row["ordinal"], row["text"])
            if not hmac.compare_digest(actual, fingerprint):
                raise HTTPException(409, {"code": "FRAGMENT_CHANGED"})
            return {
                "chunk_id": row["id"],
                "document_id": row["document_id"],
                "name": row["name"],
                "fragment": row["ordinal"] + 1,
                "text": row["text"],
                "excerpt_first_1200": row["text"][:1200],
                "fingerprint": actual,
                "claim_attribution_verified": False,
            }

    return JSONResponse(
        await asyncio.to_thread(read), headers={"Cache-Control": "private, no-store"}
    )


class Generate(Model):
    provider: Provider = "auto"


class Regenerate(Generate):
    expected_resource: UUID
    request_id: str = Field(min_length=1, max_length=200)
    confirm_regeneration: Literal[True]


def queue_regeneration(c, user, task_id, body, binding=None, mini_app=False):
    from app.privacy import active
    from app.provenance import origins_for, require
    from app.runtime import node_role

    if node_role() != "server":
        raise HTTPException(409, {"code": "STUDY_HISTORY_SERVER_ONLY"})
    expected = str(body.expected_resource)
    payload = {
        "task_id": task_id,
        "provider": body.provider,
        "expected_resource": expected,
        "regeneration_id": body.request_id,
    }
    if binding is not None:
        payload.update(source_id=binding[0], channel_id=binding[1])
        if mini_app:
            payload["mini_app"] = True
    key = "study-regenerate:" + hashlib.sha256(body.request_id.encode()).hexdigest()
    revision(c, user)
    active(c, user)
    if binding is not None:
        from app.telegram_navigation import access

        if not access(c, user, *binding):
            raise HTTPException(403, "Private chat no longer bound")
    owned_task(c, user, task_id)
    require(c, user, origins_for(c, user, "task", task_id))
    old = c.execute(
        "SELECT id,payload FROM jobs WHERE user_id=? AND dedupe_key=?", (user, key)
    ).fetchone()
    if old:
        original = json.loads(old["payload"])
        original.pop("requested_at", None)
        if original != payload:
            raise HTTPException(409, "Regeneration request ID already used for another request")
        return {"job_id": old["id"]}
    current = c.execute(
        "SELECT id FROM resources WHERE user_id=? AND task_id=?", (user, task_id)
    ).fetchone()
    if not current or current["id"] != expected:
        raise HTTPException(409, "Study materials changed; open Study Station again")
    if binding is not None:
        payload["requested_at"] = time.time()
    return {"job_id": enqueue(c, user, "study", payload, key)}


@router.post("/api/study-station/{task_id}/regenerate", status_code=202)
async def regenerate(task_id: str, body: Regenerate, user=Depends(owner)):
    def queue():
        with db(write=True) as c:
            return queue_regeneration(c, user, task_id, body)

    return await asyncio.to_thread(queue)


@router.post("/api/study-station/{task_id}/generate", status_code=202)
async def generate(task_id: str, body: Generate, user=Depends(owner)):
    def queue():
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

    return await asyncio.to_thread(queue)


@router.get("/api/study-station/{task_id}")
async def station(task_id: str, user=Depends(owner)):
    from app.study_station import load, review_question_ids
    from app.tasks import view

    def read():
        with db(read_only=True) as c:
            view(c, user, task_id)
            if not c.execute(
                "SELECT 1 FROM resources WHERE task_id=? AND user_id=?", (task_id, user)
            ).fetchone():
                return {"status": "pending"}
            result = load(c, user, task_id)
            review_ids = review_question_ids(c, user, result)
        content = result["pack"].model_dump(mode="json")
        for question in content["drills"]:
            question.pop("answer_index", None)
            question.pop("explanation", None)
        return {
            "status": "ready",
            "resource_id": result["resource_id"],
            "content": content,
            "stale": result["stale"],
            "sources": result["sources"],
            "review_question_ids": review_ids,
            "claim_citations_available": False,
        }

    return JSONResponse(
        await asyncio.to_thread(read), headers={"Cache-Control": "private, no-store"}
    )


@router.get("/api/study-station/{task_id}/mindmap")
async def mindmap(task_id: str, expected_resource: str | None = None, user=Depends(owner)):
    """Project the current permitted study slides into a bounded tree."""
    from app.study_station import load

    def read():
        with db(read_only=True) as c:
            station = load(c, user, task_id, expected_resource)
            pack = station["pack"]
            return {
                "resource_id": station["resource_id"],
                "stale": station["stale"],
                "root": {
                    "label": pack.title,
                    "children": [
                        {
                            "label": slide.title,
                            "children": [{"label": bullet} for bullet in slide.bullets],
                        }
                        for slide in pack.slides
                    ],
                },
            }

    return JSONResponse(
        await asyncio.to_thread(read), headers={"Cache-Control": "private, no-store"}
    )


@router.get("/api/study-station/{task_id}/versions")
async def study_versions(
    task_id: str, page: int = Query(default=0, ge=0, le=1000), user=Depends(owner)
):
    def read():
        from app.study_versions import list_archived

        with db(read_only=True) as c:
            return list_archived(c, user, task_id, page)

    return JSONResponse(
        await asyncio.to_thread(read), headers={"Cache-Control": "private, no-store"}
    )


@router.get("/api/study-station/{task_id}/versions/{resource_id}")
async def study_version(
    task_id: str,
    resource_id: UUID,
    page: int = Query(default=0, ge=0, le=1000),
    user=Depends(owner),
):
    def read():
        from app.study_versions import public_archive

        with db(read_only=True) as c:
            return public_archive(c, user, task_id, str(resource_id), page)

    return JSONResponse(
        await asyncio.to_thread(read), headers={"Cache-Control": "private, no-store"}
    )


@router.get("/api/study-station/{task_id}/mindmap/viewer")
async def mindmap_viewer(task_id: str, expected_resource: str | None = None, user=Depends(owner)):
    from fastapi.responses import HTMLResponse

    from app.mindmap_viewer import render

    result = await mindmap(task_id, expected_resource, user)
    return HTMLResponse(
        render(json.loads(result.body)),
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )


class DrillAnswer(Model):
    question_id: str
    answer_index: StrictInt = Field(ge=0)
    request_id: str = Field(min_length=1, max_length=200)
    expected_resource: str | None = None


@router.post("/api/study-station/{task_id}/submit-drill")
async def answer(task_id: str, body: DrillAnswer, user=Depends(owner)):
    from app.study_station import submit

    def write():
        with db(write=True) as c:
            return submit(
                c,
                user,
                task_id,
                body.question_id,
                body.answer_index,
                body.request_id,
                body.expected_resource,
            )

    return await asyncio.to_thread(write)


@router.get("/api/study-station/{task_id}/export/{format}")
async def export(
    task_id: str,
    format: Literal["docx", "pptx", "markdown", "md", "json", "anki", "tsv"],
    user=Depends(owner),
):
    from app.documents import EXPORT_MIMES
    from app.study_station import load

    def read_and_export():
        with db(read_only=True) as c:
            result = load(c, user, task_id)
        data = export_pack(result["pack"], format)
        # Exporting an Office file can take time; policy may change meanwhile.
        with db(read_only=True) as c:
            load(c, user, task_id, result["resource_id"])
        return data

    data = await asyncio.to_thread(read_and_export)
    ext = "tsv" if format in ("anki", "tsv") else ("md" if format in ("markdown", "md") else format)
    return Response(
        data,
        media_type=EXPORT_MIMES[format],
        headers={
            "Content-Disposition": f'attachment; filename="knowly-study.{ext}"',
            "Cache-Control": "private, no-store",
        },
    )


class StartTutorSession(Model):
    question_id: str | None = Field(default=None, max_length=200)


class ReplyTutorSession(Model):
    message: str = Field(min_length=1, max_length=2000)


@router.post("/api/study-station/{task_id}/tutor/sessions", status_code=201)
async def start_tutor_session(
    task_id: str,
    response: Response,
    body: StartTutorSession | None = None,
    user=Depends(owner),
):
    from app.socratic import start_session

    response.headers["Cache-Control"] = "private, no-store"
    question_id = body.question_id if body else None

    def work():
        with db(write=True) as c:
            return start_session(c, user, task_id, question_id)

    return await asyncio.to_thread(work)


@router.post("/api/study-station/{task_id}/tutor/sessions/{session_id}/reply")
async def reply_tutor_session(
    task_id: str,
    session_id: str,
    body: ReplyTutorSession,
    response: Response,
    user=Depends(owner),
):
    from app.socratic import reply_session

    response.headers["Cache-Control"] = "private, no-store"

    def work():
        with db(write=True) as c:
            return reply_session(c, user, task_id, session_id, body.message)

    return await asyncio.to_thread(work)


@router.get("/api/study-station/{task_id}/tutor/sessions/{session_id}")
async def get_tutor_session(
    task_id: str,
    session_id: str,
    response: Response,
    user=Depends(owner),
):
    from app.socratic import get_session

    response.headers["Cache-Control"] = "private, no-store"

    def work():
        with db(read_only=True) as c:
            return get_session(c, user, task_id, session_id)

    return await asyncio.to_thread(work)


@router.get("/api/study-station/{task_id}/tutor/sessions")
async def list_tutor_sessions(
    task_id: str,
    response: Response,
    user=Depends(owner),
):
    from app.socratic import list_sessions

    response.headers["Cache-Control"] = "private, no-store"

    def work():
        with db(read_only=True) as c:
            return list_sessions(c, user, task_id)

    return await asyncio.to_thread(work)
