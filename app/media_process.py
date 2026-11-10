"""Private subprocess entrypoint; all paths/flags come from deployment configuration."""

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.local_process import child_limits  # noqa: E402


def execute(args, timeout=60, **kwargs):
    return subprocess.run(args, check=True, timeout=timeout, stderr=subprocess.DEVNULL, **kwargs)


if __name__ == "__main__":
    child_limits(120)
    action = sys.argv[1]
    data = sys.stdin.buffer.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise ValueError("Too large")
    if action == "ocr":
        kind, tesseract, raster, languages = sys.argv[2:6]
        source = Path("source." + kind)
        source.write_bytes(data)
        if kind == "pdf":
            # Explicit 30-page OCR limit; never silently omit the rest of a PDF.
            from pypdf import PdfReader

            if len(PdfReader(source).pages) > 30:
                raise ValueError("OCR is limited to 30 pages")
            execute(
                [raster, "-f", "1", "-l", "30", "-scale-to", "2000", "-png", str(source), "page"],
                stdout=subprocess.DEVNULL,
            )
            images = sorted(Path(".").glob("page-*.png"), key=lambda p: int(p.stem.split("-")[-1]))
        else:
            images = [source]
        pages, texts = [], []
        for i, image in enumerate(images):
            result = execute(
                [tesseract, str(image), "stdout", "-l", languages], stdout=subprocess.PIPE
            )
            text = result.stdout.decode("utf-8").strip()
            texts.append(text)
            pages.append(
                {"title": f"Page {i + 1}", "blocks": [{"type": "paragraph", "text": text}]}
            )
        text = "\n".join(texts)
        if len(text) > 200000:
            raise ValueError("Too much OCR text")
        print(
            json.dumps(
                {
                    "kind": "document",
                    "pages": pages,
                    "text": text,
                    "needs_ocr": not bool(text),
                    "fidelity": "ocr_text",
                    "supports_fullscreen": True,
                    "engine": "tesseract-local",
                }
            )
        )
    elif action == "stt":
        binary, model, ffmpeg, threads, gpu = sys.argv[2:7]
        Path("audio.input").write_bytes(data)
        execute(
            [
                ffmpeg,
                "-nostdin",
                "-y",
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                "audio.input",
                "-t",
                "181",
                "-ac",
                "1",
                "-ar",
                "16000",
                "audio.wav",
            ],
            stdout=subprocess.DEVNULL,
        )
        import wave

        with wave.open("audio.wav") as audio:
            if audio.getnframes() / audio.getframerate() > 180:
                raise ValueError("Audio is limited to 180 seconds")
        args = [
            binary,
            "-m",
            model,
            "-f",
            "audio.wav",
            "-t",
            str(max(1, min(32, int(threads)))),
            "-l",
            "auto",
            "-otxt",
            "-of",
            "transcript",
        ]
        if gpu == "0":
            args.append("--no-gpu")
        execute(args, timeout=150, stdout=subprocess.DEVNULL)
        text = Path("transcript.txt").read_text().strip()
        if not text or len(text) > 20000:
            raise ValueError("Invalid transcript")
        print(json.dumps({"text": text, "engine": "whisper.cpp-local", "audio_stored": False}))
    elif action == "tts_ogg":
        binary, ffmpeg, voice, speed = sys.argv[2:6]
        if voice not in ("ru", "kk", "en", "ru+f3", "ru+m3", "kk+f3", "kk+m3", "en+f3", "en+m3"):
            raise ValueError("Invalid voice")
        if not 110 <= int(speed) <= 240:
            raise ValueError("Invalid speech rate")
        with Path("voice.wav").open("wb") as wav:
            execute(
                [binary, "-v", voice, "-s", speed, "--stdin", "--stdout"],
                input=data,
                stdout=wav,
                timeout=20,
            )
        execute(
            [
                ffmpeg,
                "-nostdin",
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                "voice.wav",
                "-vn",
                "-sn",
                "-dn",
                "-ac",
                "1",
                "-ar",
                "24000",
                "-c:a",
                "libopus",
                "-b:a",
                "24k",
                "-f",
                "ogg",
                "pipe:1",
            ],
            stdout=sys.stdout.buffer,
            timeout=20,
        )
    elif action == "tts":
        execute(
            [sys.argv[2], "-v", sys.argv[3], "--stdin", "--stdout"],
            input=data,
            stdout=sys.stdout.buffer,
        )
    else:
        raise ValueError("Unsupported action")
