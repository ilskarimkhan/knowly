"""Strict, bounded VTT/SRT caption parsing for user-supplied files."""

import re
from html.parser import HTMLParser

MAX_INPUT = 1024 * 1024
MAX_CUES = 5000
MAX_CUE_TEXT = 3000
TIME = r"(?:\d{2,3}:)?[0-5]\d:[0-5]\d[.,]\d{3}"
TIMING = re.compile(rf"^\s*({TIME})\s+-->\s+({TIME})(?:\s+([^\r\n]+))?\s*$")
INLINE_TIME = re.compile(rf"<({TIME})>")


def timestamp(value, ext):
    if (ext == "vtt" and "," in value) or (ext == "srt" and "." in value):
        raise ValueError("Unexpected timestamp format")
    parts = value.replace(",", ".").split(":")
    if ext == "srt" and len(parts) != 3:
        raise ValueError("SRT timestamp requires hours")
    hours = int(parts[0]) if len(parts) == 3 else 0
    minutes = int(parts[-2])
    seconds, millis = parts[-1].split(".")
    total = ((hours * 60 + minutes) * 60 + int(seconds)) * 1000 + int(millis)
    return total, f"{hours:02d}:{minutes:02d}:{int(seconds):02d}.{millis}"


class CueText(HTMLParser):
    ALLOWED = {"b", "i", "u", "ruby", "rt", "v", "lang", "c", "font"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.stack = []

    def handle_starttag(self, tag, attrs):
        base = tag.split(".", 1)[0]
        if base not in self.ALLOWED or len(self.stack) >= 32:
            raise ValueError("Unsupported caption markup")
        if base == "v":
            raw = self.get_starttag_text()
            speaker = re.fullmatch(r"<v(?:\.[\w-]+)*\s+([^<>]{1,100})>", raw, re.I)
            if not speaker:
                raise ValueError("Invalid caption speaker")
            self.parts.append(speaker.group(1).strip() + ": ")
        self.stack.append(base)

    def handle_endtag(self, tag):
        base = tag.split(".", 1)[0]
        if not self.stack or self.stack[-1] != base:
            raise ValueError("Unbalanced caption markup")
        self.stack.pop()

    def handle_data(self, data):
        self.parts.append(data)

    def handle_comment(self, data):
        raise ValueError("Unsupported caption comment")


def cue_text(value):
    value = INLINE_TIME.sub(lambda m: " [" + m.group(1) + "] ", value)
    parser = CueText()
    parser.feed(value)
    parser.close()
    if parser.stack:
        raise ValueError("Unclosed caption markup")
    text = " ".join("".join(parser.parts).split())
    if not text or len(text) > MAX_CUE_TEXT or any(ord(c) < 32 for c in text):
        raise ValueError("Invalid caption text")
    return text


def parse(data, ext):
    if ext not in ("vtt", "srt") or not 0 < len(data) <= MAX_INPUT:
        raise ValueError("Caption file exceeds limit")
    value = data.decode("utf-8-sig", errors="strict").replace("\r\n", "\n").replace("\r", "\n")
    if "\x00" in value:
        raise ValueError("Invalid caption encoding")
    blocks = re.split(r"\n[ \t]*\n", value.strip())
    if ext == "vtt":
        header = blocks.pop(0).splitlines()
        if not header or not re.fullmatch(r"WEBVTT(?:[ \t][^\n]*)?", header[0]):
            raise ValueError("Invalid WebVTT header")
        if any("-->" in line for line in header):
            raise ValueError("Caption cue is missing a separator")
    cues = []
    for block in blocks:
        lines = block.splitlines()
        if not lines:
            continue
        if ext == "vtt" and (
            re.match(r"^NOTE(?:[ \t]|$)", lines[0]) or lines[0] in ("STYLE", "REGION")
        ):
            if "-->" in block:
                raise ValueError("Invalid caption metadata block")
            continue
        offset = 0 if "-->" in lines[0] else 1
        if len(lines) <= offset + 1 or (
            ext == "srt" and (offset != 1 or not lines[0].strip().isdigit())
        ):
            raise ValueError("Invalid caption block")
        match = TIMING.fullmatch(lines[offset])
        if not match:
            raise ValueError("Invalid caption timing")
        if ext == "srt" and match.group(3):
            raise ValueError("Unsupported SRT cue settings")
        if ext == "vtt" and match.group(3):
            seen = set()
            for setting in match.group(3).split():
                name, separator, setting_value = setting.partition(":")
                if (
                    not separator
                    or name not in ("vertical", "line", "position", "size", "align", "region")
                    or name in seen
                    or not re.fullmatch(r"[A-Za-z0-9_.,%+-]{1,100}", setting_value)
                ):
                    raise ValueError("Unsupported VTT cue settings")
                seen.add(name)
        start, start_label = timestamp(match.group(1), ext)
        end, end_label = timestamp(match.group(2), ext)
        if end <= start:
            raise ValueError("Invalid caption interval")
        if any("-->" in line for line in lines[offset + 1 :]):
            raise ValueError("Caption cue is missing a separator")
        body = cue_text("\n".join(lines[offset + 1 :]))
        cues.append({"type": "paragraph", "text": f"[{start_label} – {end_label}] {body}"})
        if len(cues) > MAX_CUES:
            raise ValueError("Too many captions")
    if not cues:
        raise ValueError("Caption file contains no cues")
    return [
        {"title": f"Субтитры {i // 1000 + 1}", "blocks": cues[i : i + 1000]}
        for i in range(0, len(cues), 1000)
    ]
