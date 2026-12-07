"""Read-only, single-flight readiness; liveness never waits for a database."""

import asyncio
import os
import time

from app import db_metrics
from app.blocking import run
from app.db import db
from app.db_pool import pool_snapshot
from app.ops_alerts import evaluate_alerts, provider_health_snapshot
from app.queueing import queue_depth_snapshot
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
                "SELECT j.id,t.id,d.id,o.user_id,s.id,p.user_id,g.user_id,q.user_id,l.scope,"
                "v.id,r.request_id,a.id,cp.id "
                "FROM jobs j,tasks t,documents d,artifact_origins o,study_sessions s,"
                "device_task_progress p,cloud_grants g,queue_turns q,outbound_limits l,"
                "study_pack_versions v,study_pack_regenerations r,study_pack_attempts a,"
                "calendar_change_outbox co,calendar_oauth_sessions cs,chat_permissions cp WHERE 1=0"
            ).fetchall()
            workers = status(c)
            queues = queue_depth_snapshot(c)
        worker = workers["status"] if required == "1" else "not_required"
        pool = pool_snapshot()
        db_snap = db_metrics.snapshot()
        providers = provider_health_snapshot()
        alerts = evaluate_alerts(
            queues=queues,
            worker=workers,
            worker_required=(required == "1"),
            db_snapshot=db_snap,
            providers=providers,
            emit=True,
        )
        latest = workers.get("latest") or {}
        instances = workers.get("instances") or {}
        return {
            "status": "ready" if worker in ("ready", "not_required") else "not_ready",
            "database": "ready",
            "worker": worker,
            "pool": {
                **pool,
                "timeout_errors": db_snap["timeout_errors_since_process_start"],
            },
            "queues": queues,
            "worker_heartbeat": {
                "status": workers["status"],
                "heartbeat_age_seconds": latest.get("heartbeat_age_seconds")
                if isinstance(latest, dict)
                else None,
                "heartbeat_ttl_seconds": workers.get("heartbeat_ttl_seconds"),
                "ready_instances": instances.get("ready", 0),
                "degraded_instances": instances.get("degraded", 0),
                "stale_instances": instances.get("stale", 0),
            },
            "alerts": alerts,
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
