"""Read-only, single-flight readiness; liveness never waits for a database."""

import asyncio
import os
import time

from app.blocking import run
from app.db import db
from app.runtime import node_role
from app.worker_health import status

FAILURE = {"status": "not_ready", "database": "unavailable", "worker": "unknown"}


def check():
    try:
        from app.recovery import locked

        if locked():
            return dict(FAILURE)
        required = os.getenv("KNOWLY_REQUIRE_WORKER", "1" if node_role() == "server" else "0")
        if required not in ("0", "1"):
            raise ValueError("Invalid worker readiness configuration")
        with db(read_only=True, initialize=False) as c:
            # Resolve essential tables/columns without scanning user rows or DDL.
            c.execute(
                "SELECT j.id,t.id,d.id,o.user_id,s.id,p.user_id,g.user_id,q.user_id,l.scope,v.id,r.request_id,a.id "
                "FROM jobs j,tasks t,documents d,artifact_origins o,study_sessions s,"
                "device_task_progress p,cloud_grants g,queue_turns q,outbound_limits l,"
                "study_pack_versions v,study_pack_regenerations r,study_pack_attempts a,"
                "calendar_change_outbox co,calendar_oauth_sessions cs WHERE 1=0"
            ).fetchall()
            workers = status(c)
        worker = workers["status"] if required == "1" else "not_required"
        return {
            "status": "ready" if worker in ("ready", "not_required") else "not_ready",
            "database": "ready",
            "worker": worker,
        }
    except Exception:
        return dict(FAILURE)


async def probe():
    loop = asyncio.get_running_loop()
    value = getattr(loop, "_knowly_readiness", None)
    if value is None:
        value = {"task": None, "finished": 0}
        loop._knowly_readiness = value
    task = value["task"]
    if task is None or (task.done() and time.monotonic() - value["finished"] >= 1):
        task = asyncio.create_task(run(check))
        value["task"] = task

        def finished(work):
            value["finished"] = time.monotonic()
            if not work.cancelled():
                work.exception()

        task.add_done_callback(finished)
    try:
        # Do not cancel a physical DB thread or submit a replacement while it is
        # still running. Other requests share this same bounded, owned probe.
        return await asyncio.wait_for(asyncio.shield(task), 2)
    except Exception:
        return dict(FAILURE)
