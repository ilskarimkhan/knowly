"""Never present a known partial parse as a complete extraction."""

from fastapi import HTTPException


def require_complete(preview):
    if preview.get("partial") is True:
        raise HTTPException(
            422, {"code": "DOCUMENT_PARTIAL", "message": "Some document content could not be read."}
        )


def summary(preview):
    partial = preview.get("partial")
    return {
        "coverage": "partial" if partial is True else "complete" if partial is False else "unknown",
        "warnings": preview.get("warnings", []),
        "omitted_ranges": preview.get("omitted_ranges", []),
    }
