"""Local, non-authoritative hints for the already permitted volatile buffer."""

import re

_SHORT_REPLY = re.compile(
    r"^(?:ок(?:ей)?|ага|да|нет|спасибо|ясно|понятно|ok|thanks)[.!?\s]*$", re.I
)


def is_short_reply(normalized):
    return bool(_SHORT_REPLY.fullmatch(normalized))


def review_hints(events):
    """Return hints by sequence; compare complete texts only within the same chat.

    No message is removed, sorted, labelled spam, or sent outside this process.
    The input is the existing bounded local buffer and the result holds no text.
    """
    seen = set()
    result = {}
    for event in events:
        if event["truncated"]:
            continue
        normalized = " ".join(event["text"].casefold().split())
        if not normalized:
            continue
        reasons = []
        if is_short_reply(normalized):
            reasons.append("short_reply")
        key = (event["chat_id"], normalized)
        if key in seen:
            reasons.append("repeated_text")
        seen.add(key)
        if reasons:
            result[event["sequence"]] = reasons
    return result
