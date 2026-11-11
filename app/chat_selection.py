"""Offline selection prototype; deliberately disconnected from live chat and AI.

The caller owns the input and must already have a lawful basis for processing it.
Scores are simple review hints, never classifications of truth or intent.
"""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.personal_rules import PersonalRules, matches


@dataclass(frozen=True)
class Message:
    chat_id: str
    message_id: int
    timestamp: datetime
    text: str
    outgoing: bool
    reply_to: int | None = None


@dataclass(frozen=True)
class Candidate:
    chat_id: str
    message_id: int
    priority: str
    reasons: tuple[str, ...]
    context_ids: tuple[int, ...]


_ACK = re.compile(r"^(?:ок(?:ей)?|ага|да|нет|спасибо|ясно|понятно|ok|thanks)[.!?\s]*$", re.I)


def review(messages, *, rules, now, window_hours=24, limit=20):
    """Review allowed IDs, including unmatched items and explicit overflow counts.

    Context is restricted to at most three explicitly linked parents in the same chat,
    inside both time limits and permitted by the chat rules. A parent without a
    keyword match requires explicit review_unmatched permission. No history is
    fetched. This function performs no semantic or fact verification.
    """
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must have a timezone")
    if type(window_hours) is not int or type(limit) is not int:
        raise ValueError("invalid window or limit")
    if not 1 <= window_hours <= 168 or not 1 <= limit <= 50:
        raise ValueError("invalid window or limit")
    if len(messages) > 500 or len(rules) > 30:
        raise ValueError("input too large")
    parsed_rules = PersonalRules.model_validate({"rules": list(rules.values())})
    if set(rules) != {rule.chat_id for rule in parsed_rules.rules}:
        raise ValueError("rule keys must match selected chat ids")
    rules = {rule.chat_id: rule.model_dump() for rule in parsed_rules.rules}
    now = now.astimezone(timezone.utc)
    allowed = {}
    keys = set()
    for message in messages:
        if (
            not isinstance(message, Message)
            or not isinstance(message.text, str)
            or not isinstance(message.chat_id, str)
        ):
            raise ValueError("invalid message")
        if (
            not isinstance(message.message_id, int)
            or isinstance(message.message_id, bool)
            or message.message_id <= 0
            or (
                message.reply_to is not None
                and (type(message.reply_to) is not int or message.reply_to <= 0)
            )
            or type(message.outgoing) is not bool
            or not isinstance(message.timestamp, datetime)
            or message.timestamp.tzinfo is None
            or message.timestamp.utcoffset() is None
            or not message.text.strip()
            or len(message.text) > 10000
        ):
            raise ValueError("invalid message")
        key = (message.chat_id, message.message_id)
        if key in keys:
            raise ValueError("duplicate message identity")
        keys.add(key)
        rule = rules.get(message.chat_id)
        when = message.timestamp.astimezone(timezone.utc)
        if not rule:
            continue
        cutoff = now - timedelta(hours=min(window_hours, rule["max_age_hours"]))
        if not cutoff < when <= now:
            continue
        # A nonmatching parent may be used only if the caller opted in to
        # reviewing such messages; exclusions and direction always apply.
        context_rule = {**rule, "include": [], "match_all": True}
        if matches(context_rule, message.text, message.outgoing) and (
            matches(rule, message.text, message.outgoing) or rule["review_unmatched"]
        ):
            allowed[key] = message

    ordered = sorted(allowed.values(), key=lambda m: (m.timestamp, m.chat_id, m.message_id))
    seen = set()
    ranked = []
    unmatched = []
    for message in ordered:
        rule = rules[message.chat_id]
        ancestors = []
        visited = {message.message_id}
        current = message
        for _ in range(3):
            parent = allowed.get((message.chat_id, current.reply_to))
            if not parent or parent.message_id in visited or parent.timestamp > current.timestamp:
                break
            ancestors.append(parent)
            visited.add(parent.message_id)
            current = parent
        direct_match = matches(rule, message.text, message.outgoing)
        parent_match = any(matches(rule, parent.text, parent.outgoing) for parent in ancestors)
        if not direct_match and not parent_match:
            unmatched.append(
                (
                    Candidate(message.chat_id, message.message_id, "unmatched", ("no_match",), ()),
                    message.timestamp,
                )
            )
            continue
        normalized = " ".join(message.text.casefold().split())
        duplicate = (message.chat_id, normalized) in seen
        seen.add((message.chat_id, normalized))
        reasons = []
        if duplicate:
            reasons.append("repeated_text")
        acknowledgement = bool(_ACK.fullmatch(normalized))
        if acknowledgement and not ancestors:
            reasons.append("short_acknowledgement")
        if not direct_match:
            reasons.append("reply_to_matching_message")
        context = tuple(parent.message_id for parent in reversed(ancestors))
        if context:
            reasons.append("reply_context")
        candidate = Candidate(
            message.chat_id,
            message.message_id,
            "low" if duplicate or (acknowledgement and not context) else "normal",
            tuple(reasons),
            context,
        )
        ranked.append((candidate, message.timestamp))
    ranked.sort(key=lambda item: (item[0].priority == "normal", item[1]), reverse=True)
    unmatched.sort(key=lambda item: item[1], reverse=True)
    categories = {
        "normal": [item for item, _ in ranked if item.priority == "normal"],
        "low": [item for item, _ in ranked if item.priority == "low"],
        "unmatched": [item for item, _ in unmatched],
    }
    return {
        key: {"items": items[:limit], "total": len(items), "omitted": max(0, len(items) - limit)}
        for key, items in categories.items()
    }


def select(messages, *, rules, now, window_hours=24, limit=20):
    """Compatibility view of ranked matches; use review() to inspect unmatched IDs."""
    result = review(messages, rules=rules, now=now, window_hours=window_hours, limit=limit)
    return (result["normal"]["items"] + result["low"]["items"])[:limit]
