"""Revoke stored Business settings while holding the owner's revision lock."""

import time


def retire_business_messages(c, user, source_id):
    # Conservative policy: settings changes invalidate all content captured
    # under the previous policy, including already-derived artifacts.
    from app.telegram_business_ingest import _retire_event

    while True:
        rows = c.execute(
            "SELECT m.event_id FROM messages m JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id WHERE m.user_id=? AND m.source_id=? AND d.mode='business' LIMIT 500",
            (user, source_id),
        ).fetchall()
        if not rows:
            return
        for row in rows:
            _retire_event(c, user, source_id, row["event_id"])


def revoke_for_source(c, user, source_id):
    row = c.execute(
        "SELECT revoked FROM telegram_business_bindings WHERE user_id=? AND source_id=?",
        (user, source_id),
    ).fetchone()
    if not row or row["revoked"]:
        return False
    retire_business_messages(c, user, source_id)
    c.execute(
        "UPDATE telegram_business_bindings SET connection_hash='',connection_cipher='',rules_cipher='',owner_chat_id='',source_secret_hash='',revoked=1,version=version+1,updated_at=? WHERE user_id=? AND source_id=?",
        (time.time(), user, source_id),
    )
    return True
