"""Provision a local user. Store the printed token securely."""

import hashlib
import secrets
from uuid import uuid4

from app.db import db

if __name__ == "__main__":
    token = secrets.token_urlsafe(32)
    user = str(uuid4())
    with db() as c:
        c.execute(
            "INSERT INTO users VALUES(?,?)", (user, hashlib.sha256(token.encode()).hexdigest())
        )
    print(f"user_id={user}\naccess_token={token}")
