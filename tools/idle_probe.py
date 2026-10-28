"""Idle measurement used by the isolated tools.load_probe --idle-probe runner."""

import asyncio
import hashlib
import json
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from tools.load_probe import distribution


async def scenario(config):
    from app import worker
    from app.db import Connection, db
    from app.readiness import check

    user = str(uuid4())
    with db(write=True) as c:
        c.execute("INSERT INTO users VALUES(?,?)", (user, user))
    counts = {"claims": 0, "app_sql_execute": 0}
    lock = threading.Lock()
    dispatched, completed = {}, set()
    original_claim, original_execute, original_complete = (
        worker.claim,
        Connection.execute,
        worker.complete,
    )

    def claim(*args, **kwargs):
        with lock:
            counts["claims"] += 1
        return original_claim(*args, **kwargs)

    def execute(*args, **kwargs):
        with lock:
            counts["app_sql_execute"] += 1
        return original_execute(*args, **kwargs)

    async def dispatch(job):
        dispatched[job["dedupe_key"]] = time.perf_counter()
        return {"status": "synthetic"}

    def complete(job, result):
        saved = original_complete(job, result)
        if saved:
            completed.add(job["dedupe_key"])
        return saved

    async def no_http(*args, **kwargs):
        raise AssertionError("Real provider HTTP is disabled")

    # A separate process only inserts into the newly created disposable DB.
    # It sends no local events to the worker, so SQL reconciliation is required.
    producer = """
import json,sys,time
from app.db import db
from app.service import enqueue
data=json.load(sys.stdin)
started=time.perf_counter()
with db(write=True) as c:
    enqueue(c,data['user'],data['kind'],{},data['key'])
print(json.dumps({'queued_at':started}))
"""
    latency = {"fast": [], "service": [], "compute": []}
    task = None
    with (
        patch.object(worker, "claim", claim),
        patch.object(Connection, "execute", execute),
        patch.object(worker, "dispatch", dispatch),
        patch.object(worker, "complete", complete),
        patch("httpx.AsyncHTTPTransport.handle_async_request", no_http),
    ):
        try:
            task = asyncio.create_task(worker.loop())
            async with asyncio.timeout(15):
                while (await asyncio.to_thread(check))["status"] != "ready":
                    if task.done():
                        await task
                    await asyncio.sleep(0.02)
            # Let the previous implementation reach its full idle backoff.
            await asyncio.sleep(2)
            with lock:
                before = dict(counts)
            began = time.perf_counter()
            await asyncio.sleep(3)
            idle_seconds = time.perf_counter() - began
            with lock:
                idle = {key: value - before[key] for key, value in counts.items()}
            ready_after_idle = (await asyncio.to_thread(check))["status"] == "ready"
            for number in range(config["rounds"]):
                for kind, lane in (("reply", "fast"), ("renew", "service"), ("study", "compute")):
                    key = f"idle-{number}-{kind}"
                    process = await asyncio.create_subprocess_exec(
                        sys.executable,
                        "-c",
                        producer,
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    try:
                        output, _ = await asyncio.wait_for(
                            process.communicate(
                                json.dumps({"user": user, "kind": kind, "key": key}).encode()
                            ),
                            10,
                        )
                        if process.returncode:
                            raise RuntimeError("Synthetic producer failed")
                        queued = json.loads(output)["queued_at"]
                    finally:
                        if process.returncode is None:
                            process.kill()
                            await process.wait()
                    async with asyncio.timeout(5):
                        while key not in completed:
                            if task.done():
                                await task
                            await asyncio.sleep(0.01)
                    latency[lane].append(max(0, dispatched[key] - queued) * 1000)
        finally:
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
    with db(read_only=True) as c:
        final = {
            r["status"]: r["n"]
            for r in c.execute("SELECT status,count(*) AS n FROM jobs GROUP BY status").fetchall()
        }
    expected = config["rounds"] * 3
    checks = {
        "ready_after_idle": ready_after_idle,
        "all_receipts_completed": final == {"completed": expected},
        "all_external_process_jobs_observed": len(dispatched) == expected,
    }
    return {
        "schema_version": 1,
        "scope": "synthetic_single_worker_external_process_producer",
        "configuration": config,
        "worker_sha256": hashlib.sha256(Path(worker.__file__).read_bytes()).hexdigest(),
        "probe_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "idle_seconds": round(idle_seconds, 3),
        "idle": idle,
        "enqueue_start_to_dispatch": {key: distribution(values) for key, values in latency.items()},
        "final_statuses": final,
        "checks": checks,
        "passed": all(checks.values()),
        "limitations": [
            "No live providers or phone",
            "Latency includes producer admission and commit",
            "SQL count covers Connection.execute, excluding driver BEGIN/COMMIT/reset",
            "One short idle interval and few samples, not production p95",
            "Dispatch bodies are synthetic; actual SQL claim, completion and leases are used",
        ],
    }
