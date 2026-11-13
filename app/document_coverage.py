"""Never present a known partial parse as a complete extraction."""

from fastapi import HTTPException


def require_complete(preview):
    if preview.get("partial") is True:
        raise HTTPException(
            422, {"code": "DOCUMENT_PARTIAL", "message": "Some document content could not be read."}
        )


def summary(preview):
    partial = preview.get("partial")
    warnings = preview.get("warnings", [])
    omitted = preview.get("omitted_ranges", [])
    reasons = [
        f"{w['location']}: {w['detail']}"
        for w in warnings
        if isinstance(w, dict) and "detail" in w and "location" in w
    ]
    return {
        "coverage": "partial" if partial is True else "complete" if partial is False else "unknown",
        "warnings": warnings,
        "omitted_ranges": omitted,
        "incompleteness_reasons": reasons,
    }
