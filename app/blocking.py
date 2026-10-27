"""Bounded offload for synchronous application I/O; cancellation keeps real capacity."""

import asyncio
import os
import time

from fastapi import HTTPException


class State:
    def __init__(self):
        try:
            self.limit = max(1, min(32, int(os.getenv("KNOWLY_BLOCKING_CONCURRENCY", "8"))))
            self.max_waiters = max(0, min(256, int(os.getenv("KNOWLY_BLOCKING_MAX_WAITERS", "64"))))
            self.wait_seconds = max(
                0.01, min(10, float(os.getenv("KNOWLY_BLOCKING_WAIT_SECONDS", "2")))
            )
        except ValueError:
            raise HTTPException(503, "Invalid blocking work configuration") from None
        self.gate = asyncio.Semaphore(self.limit)
        self.active = set()
        self.waiting = 0
        self.completed = 0
        self.rejected = 0
        self.cancelled_waiters = 0
        self.last_wait_ms = 0.0
        self.last_run_ms = 0.0


def state():
    loop = asyncio.get_running_loop()
    value = getattr(loop, "_knowly_blocking_state", None)
    if value is None:
        value = State()
        # Lifetime follows this event loop, including isolated tests. No global
        # map can retain closed loops through semaphore/future reference cycles.
        loop._knowly_blocking_state = value
    return value


def snapshot():
    value = state()
    return {
        "scope": "process_event_loop",
        "capacity": value.limit,
        "active": len(value.active),
        "waiting": value.waiting,
        "max_waiters": value.max_waiters,
        "completed": value.completed,
        "rejected": value.rejected,
        "cancelled_waiters": value.cancelled_waiters,
        "last_wait_ms": round(value.last_wait_ms, 1),
        "last_run_ms": round(value.last_run_ms, 1),
    }


def unavailable():
    return HTTPException(503, {"code": "BLOCKING_CAPACITY_EXCEEDED"}, headers={"Retry-After": "1"})


async def run(function, /, *args, **kwargs):
    """Do not put async functions here or hold a DB connection across this await.

    A cancelled caller stops waiting, not the synchronous thread. Its slot is
    released only when that thread really finishes. Work waiting for a slot is
    never submitted after timeout/cancellation. Transactions own their rollback
    semantics; a caller needing a returned receipt on cancellation must shield
    and settle its own task (e.g. AI usage reservation).
    """
    value = state()
    if value.gate.locked() and value.waiting >= value.max_waiters:
        value.rejected += 1
        raise unavailable()
    started = time.perf_counter()
    value.waiting += 1
    try:
        await asyncio.wait_for(value.gate.acquire(), timeout=value.wait_seconds)
    except TimeoutError:
        value.rejected += 1
        raise unavailable() from None
    finally:
        value.waiting -= 1
    value.last_wait_ms = (time.perf_counter() - started) * 1000
    launched = time.perf_counter()
    try:
        task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    except BaseException:
        value.gate.release()
        raise
    value.active.add(task)

    def finished(work):
        value.active.discard(work)
        value.completed += 1
        value.last_run_ms = (time.perf_counter() - launched) * 1000
        value.gate.release()
        # Retrieve late failures even when the original request was cancelled.
        if not work.cancelled():
            work.exception()

    task.add_done_callback(finished)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        value.cancelled_waiters += 1
        raise
