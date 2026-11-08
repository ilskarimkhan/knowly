"""Revoke stored Business settings while holding the owner's revision lock."""

import time


def revoke_for_source(c, user, source_id):
    row = c.execute(
        "SELECT revoked FROM telegram_business_bindings WHERE user_id=? AND source_id=?",
        (user, source_id),
    ).fetchone()
    if not row or row["revoked"]:
        return False
    c.execute(
        "UPDATE telegram_business_bindings SET connection_hash='',connection_cipher='',rules_cipher='',owner_chat_id='',source_secret_hash='',revoked=1,version=version+1,updated_at=? WHERE user_id=? AND source_id=?",
        (time.time(), user, source_id),
    )
    return True
