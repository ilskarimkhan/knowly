"""Order revisions within one source message, independent of delivery order."""

from datetime import datetime

from fastapi import HTTPException


def require_current_message(c, user, message_id):
    current = c.execute(
        "SELECT m.source_id,m.event_id,d.channel_id,d.external_id,d.occurred_at,s.platform FROM messages m JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id JOIN sources s ON s.id=m.source_id AND s.user_id=m.user_id WHERE m.id=? AND m.user_id=?",
        (message_id, user),
    ).fetchone()
    if not current:
        # Legacy/manual messages without source metadata cannot supersede others.
        return None
    peers = c.execute(
        "SELECT m.event_id,d.occurred_at FROM messages m JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id WHERE m.user_id=? AND m.source_id=? AND d.channel_id=? AND d.external_id=? AND m.id<>?",
        (user, current["source_id"], current["channel_id"], current["external_id"], message_id),
    ).fetchall()
    try:
        stamp = datetime.fromisoformat(current["occurred_at"])
        if stamp.tzinfo is None:
            raise ValueError("Naive source timestamp")
        for peer in peers:
            other = datetime.fromisoformat(peer["occurred_at"])
            if other.tzinfo is None:
                raise ValueError("Naive source timestamp")
            if other > stamp:
                raise HTTPException(409, "Source message has a newer revision; review it first")
            if other != stamp:
                continue
            # Telegram update IDs are provider order, unlike local arrival/UUID order.
            if (
                current["platform"] == "telegram"
                and current["event_id"].isascii()
                and current["event_id"].isdecimal()
                and peer["event_id"].isascii()
                and peer["event_id"].isdecimal()
                and current["event_id"] != peer["event_id"]
            ):
                if int(peer["event_id"]) > int(current["event_id"]):
                    raise HTTPException(409, "Source message has a newer revision; review it first")
            else:
                # Opaque IDs have no ordering contract: never resolve a tie by arrival.
                raise HTTPException(409, "Source revision order is ambiguous; review the source")
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(409, "Source revision order cannot be verified") from None
    return current
