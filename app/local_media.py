"""Local OCR, whisper.cpp STT and optional eSpeak NG TTS. No model downloads."""

import json
import os
import shutil
from pathlib import Path

from fastapi import HTTPException

from app.local_process import run

MAX_BYTES = 10 * 1024 * 1024


async def recognize(name, data, pages=None):
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Maximum file size is 10 MiB")
    if not shutil.which("tesseract"):
        raise HTTPException(503, {"code": "LOCAL_OCR_NOT_CONFIGURED"})
    if data.startswith(b"%PDF-"):
        kind = "pdf"
        if not shutil.which("pdftoppm"):
            raise HTTPException(503, "Install Poppler for scanned PDF OCR")
    elif data.startswith(b"\x89PNG\r\n\x1a\n"):
        kind = "png"
    elif data.startswith(b"\xff\xd8\xff"):
        kind = "jpg"
    else:
        raise HTTPException(415, "Local OCR supports PNG, JPEG and PDF")
    if pages is not None and (
        kind != "pdf"
        or not isinstance(pages, list)
        or not 1 <= len(pages) <= 3
        or any(type(page) is not int or not 1 <= page <= 100 for page in pages)
        or pages != sorted(set(pages))
    ):
        raise HTTPException(422, "Select up to three distinct PDF pages")
    result = await run(
        "media_process.py",
        [
            "ocr_pages" if pages is not None else "ocr",
            kind,
            shutil.which("tesseract"),
            shutil.which("pdftoppm") or "",
            os.getenv("KNOWLY_OCR_LANGUAGES", "eng"),
            *([",".join(map(str, pages))] if pages is not None else []),
        ],
        data,
        90,
    )
    parsed = json.loads(result)
    if not parsed["text"].strip():
        raise HTTPException(422, "OCR found no readable text")
    return parsed


async def transcribe(data):
    if not 0 < len(data) <= MAX_BYTES:
        raise HTTPException(413, "Audio must be between 1 byte and 10 MiB")
    binary = shutil.which(os.getenv("WHISPER_CPP_BIN", "whisper-cli"))
    model = os.getenv("WHISPER_MODEL_PATH", "")
    ffmpeg = shutil.which("ffmpeg")
    if not binary or not ffmpeg or not Path(model).is_file():
        raise HTTPException(503, {"code": "LOCAL_SPEECH_NOT_CONFIGURED"})
    if os.getenv("KNOWLY_PARSER_SANDBOX") == "required":
        # GPU/STT need a dedicated worker sandbox with explicit model/device mounts.
        raise HTTPException(503, "Use a dedicated speech worker with approved model/device mounts")
    return json.loads(
        await run(
            "media_process.py",
            [
                "stt",
                binary,
                str(Path(model).resolve()),
                ffmpeg,
                os.getenv("KNOWLY_CPU_THREADS", "4"),
                os.getenv("KNOWLY_GPU_LAYERS", "auto"),
            ],
            data,
            180,
        )
    )


async def speak(text):
    binary = shutil.which("espeak-ng")
    if not binary:
        raise HTTPException(503, "Install eSpeak NG for local speech synthesis")
    return await run(
        "media_process.py", ["tts", binary, os.getenv("KNOWLY_TTS_VOICE", "en")], text.encode(), 20
    )


async def speak_ogg(text, language, variant, speed):
    if not isinstance(text, str) or not text.strip() or len(text) > 700:
        raise HTTPException(422, {"code": "VOICE_OUTPUT_INVALID"})
    if (
        language not in ("ru", "kk", "en")
        or variant not in ("default", "f3", "m3")
        or type(speed) is not int
        or not 110 <= speed <= 240
    ):
        raise HTTPException(422, {"code": "VOICE_OUTPUT_INVALID"})
    binary, ffmpeg = shutil.which("espeak-ng"), shutil.which("ffmpeg")
    if not binary or not ffmpeg:
        raise HTTPException(503, {"code": "LOCAL_TTS_NOT_CONFIGURED"})
    voice = language if variant == "default" else language + "+" + variant
    data = await run(
        "media_process.py", ["tts_ogg", binary, ffmpeg, voice, str(speed)], text.encode("utf-8"), 45
    )
    from app.ogg_opus import validate

    validate(data, 180)
    return data
