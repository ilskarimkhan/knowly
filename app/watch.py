"""Periodic reconciliation: stale plan previews and Graph subscription renewal."""

import time

from app.db import db
from app.service import enqueue


def tick():
    with db(write=True) as c:
        for row in c.execute(
            "SELECT p.id,p.user_id,s.revision FROM plans p JOIN user_state s ON s.user_id=p.user_id WHERE p.base_revision<>s.revision"
        ).fetchall():
            enqueue(
                c,
                row["user_id"],
                "replan",
                {"plan_id": row["id"]},
                f"replan:{row['id']}:{row['revision']}",
            )
        rows = c.execute(
            "SELECT s.id,s.user_id,s.source_id,s.expires_at FROM subscriptions s JOIN source_options o ON o.source_id=s.source_id AND o.user_id=s.user_id WHERE o.enabled=1 AND s.expires_at<?",
            (time.time() + 600,),
        ).fetchall()
        for row in rows:
            enqueue(
                c,
                row["user_id"],
                "renew",
                {"source_id": row["source_id"], "subscription_id": row["id"]},
                f"renew:{row['id']}:{row['expires_at']}",
            )
