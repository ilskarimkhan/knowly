"""Metadata-only parser for a future Telegram Business adapter.

No subscriptions, persistence, message content or agent integration are enabled.
This parser is not an authorization or a replay-protection mechanism.
"""

from dataclasses import dataclass

BUSINESS_KEYS = frozenset(
    {
        "business_connection",
        "business_message",
        "edited_business_message",
        "deleted_business_messages",
    }
)


@dataclass(frozen=True, repr=False)
class BusinessEvent:
    update_id: int
    kind: str
    connection_id: str
    owner_telegram_id: int | None = None
    owner_chat_id: int | None = None
    enabled: bool | None = None
    can_reply: bool = False
    can_mark_read: bool = False
    chat_id: int | None = None
    message_ids: tuple[int, ...] = ()


def _int(value, *, positive=True):
    if type(value) is not int or abs(value) > 2**52 or (positive and value <= 0) or value == 0:
        raise ValueError("Invalid Telegram identifier")
    return value


def _connection(value):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 256
        or any(ord(c) < 33 or ord(c) > 126 for c in value)
    ):
        raise ValueError("Invalid business connection identifier")
    return value


def parse_business_update(payload):
    """Parse synthetic or provider update metadata without retaining message content."""
    if not isinstance(payload, dict):
        raise ValueError("Expected an update object")
    keys = BUSINESS_KEYS.intersection(payload)
    if len(keys) != 1 or any(
        key in payload
        for key in (
            "message",
            "edited_message",
            "channel_post",
            "edited_channel_post",
            "callback_query",
        )
    ):
        raise ValueError("Expected exactly one business event")
    kind = next(iter(keys))
    event = payload[kind]
    if not isinstance(event, dict):
        raise ValueError("Invalid business event")
    update_id = payload.get("update_id")
    if type(update_id) is not int or not 0 <= update_id <= 2**52:
        raise ValueError("Invalid update identifier")
    if kind == "business_connection":
        owner = event.get("user")
        rights = event.get("rights", {})
        if (
            not isinstance(owner, dict)
            or not isinstance(rights, dict)
            or type(event.get("is_enabled")) is not bool
        ):
            raise ValueError("Invalid business connection")
        for field in ("can_reply", "can_read_messages"):
            if field in rights and type(rights[field]) is not bool:
                raise ValueError("Invalid business rights")
        return BusinessEvent(
            update_id,
            kind,
            _connection(event.get("id")),
            owner_telegram_id=_int(owner.get("id")),
            owner_chat_id=_int(event.get("user_chat_id")),
            enabled=event["is_enabled"],
            can_reply=rights.get("can_reply", False),
            can_mark_read=rights.get("can_read_messages", False),
        )
    connection_id = _connection(event.get("business_connection_id"))
    chat = event.get("chat")
    if not isinstance(chat, dict) or chat.get("type") != "private":
        raise ValueError("Only private business chats are supported")
    chat_id = _int(chat.get("id"))
    if kind == "deleted_business_messages":
        ids = event.get("message_ids")
        if not isinstance(ids, list) or not 1 <= len(ids) <= 100:
            raise ValueError("Invalid deleted messages")
        normalized = tuple(_int(i) for i in ids)
        if len(normalized) != len(set(normalized)):
            raise ValueError("Duplicate deleted messages")
        return BusinessEvent(
            update_id, kind, connection_id, chat_id=chat_id, message_ids=normalized
        )
    return BusinessEvent(
        update_id,
        kind,
        connection_id,
        chat_id=chat_id,
        message_ids=(_int(event.get("message_id")),),
    )
