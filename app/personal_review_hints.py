"""Local, non-authoritative hints for the already permitted volatile buffer."""

import re
from datetime import datetime, timezone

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


def contextual_hints(events, rules, *, now=None):
    """Re-evaluate only complete, already-permitted snapshots; never fetch or persist.

    Unknown direction and truncated snapshots remain unclassified. Hints are
    transient metadata, not a truth, relevance, spam or completeness judgment.
    """
    if not rules:
        return {}
    from app.chat_selection import Message, review

    items, sequences = [], {}
    for event in events:
        if event.get("truncated") or type(event.get("_outgoing")) is not bool:
            continue
        try:
            timestamp = datetime.fromisoformat(event["source_time"])
        except (KeyError, TypeError, ValueError):
            continue
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            continue
        item = Message(
            chat_id=event["chat_id"],
            message_id=event["message_id"],
            timestamp=timestamp,
            text=event["text"],
            outgoing=event["_outgoing"],
            reply_to=event.get("_reply_to_id"),
        )
        items.append(item)
        sequences[(item.chat_id, item.message_id)] = event["sequence"]
    results = review(
        items, rules=rules, now=now or datetime.now(timezone.utc), limit=50, window_hours=168
    )
    return {
        sequences[(candidate.chat_id, candidate.message_id)]: {
            "priority": candidate.priority,
            "reasons": list(candidate.reasons),
        }
        for group in results.values()
        for candidate in group["items"]
    }
