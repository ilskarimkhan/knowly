"""Verify literal references without claiming semantic entailment."""

import hmac

from fastapi import HTTPException

from app.agent import check_context_documents, decode_response
from app.knowledge import fragment_fingerprint
from app.privacy import active
from app.provenance import document_origin, require, response_origins


def verify(c, user, request_id, chunk_id, claim, quote):
    active(c, user)
    if not claim.strip() or not quote.strip():
        raise HTTPException(422, "Claim and quote must not be blank")
    row = c.execute(
        "SELECT response FROM conversations WHERE user_id=? AND request_id=?", (user, request_id)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Conversation not found")
    result = decode_response(row["response"])
    check_context_documents(c, user, result.get("context_documents"))
    require(c, user, response_origins(result))
    sources = result.get("search_sources")
    if not isinstance(sources, list):
        raise HTTPException(409, {"code": "SEARCH_EVIDENCE_UNAVAILABLE"})
    matches = [
        source
        for source in sources
        if isinstance(source, dict) and source.get("chunk_id") == chunk_id
    ]
    if len(matches) != 1:
        raise HTTPException(404, "Fragment not found in this response")
    source = matches[0]
    if (
        not isinstance(source.get("fingerprint"), str)
        or type(source.get("context_characters")) is not int
        or not 0 <= source["context_characters"] <= 1200
    ):
        raise HTTPException(409, {"code": "SEARCH_EVIDENCE_UNAVAILABLE"})
    fragment = c.execute(
        "SELECT id,document_id,ordinal,text FROM chunks WHERE user_id=? AND id=?", (user, chunk_id)
    ).fetchone()
    if not fragment or fragment["document_id"] != source.get("document_id"):
        raise HTTPException(409, {"code": "FRAGMENT_CHANGED"})
    require(c, user, [document_origin(fragment["document_id"])])
    digest = fragment_fingerprint(fragment["document_id"], fragment["ordinal"], fragment["text"])
    if (
        not hmac.compare_digest(digest, source["fingerprint"])
        or len(fragment["text"][:1200]) != source["context_characters"]
    ):
        raise HTTPException(409, {"code": "FRAGMENT_CHANGED"})
    reply = result.get("reply")
    if not isinstance(reply, str):
        raise HTTPException(409, {"code": "SEARCH_EVIDENCE_UNAVAILABLE"})
    claim_start = reply.find(claim)
    quote_start = fragment["text"][: source["context_characters"]].find(quote)
    if claim_start < 0 or quote_start < 0:
        raise HTTPException(422, {"code": "LITERAL_EVIDENCE_NOT_FOUND"})
    return {
        "request_id": request_id,
        "chunk_id": chunk_id,
        "document_id": fragment["document_id"],
        "claim_start": claim_start,
        "claim_end": claim_start + len(claim),
        "quote_start": quote_start,
        "quote_end": quote_start + len(quote),
        "offset_unit": "unicode_codepoints",
        "claim_in_reply": True,
        "quote_in_model_context": True,
        "semantic_support_verified": False,
    }
