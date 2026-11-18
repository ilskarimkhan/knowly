"""One read-only reconciliation loop per worker, no session-affine notifications."""

import asyncio
import logging
import time

from app.db import db
from app.queueing import FAST_JOBS, SERVICE_JOBS, sql_kinds
from app.worker_health import activity

INTERVAL = 0.25
BUSY_INTERVAL = 1.0
_log = logging.getLogger("knowly.performance")


def ready(lanes=None):
    fast, service = sql_kinds(FAST_JOBS), sql_kinds(SERVICE_JOBS)
    filters = {
        "fast": f"kind IN ({fast})",
        "service": f"kind IN ({service})",
        "compute": f"kind NOT IN ({fast},{service})",
    }
    if lanes is not None:
        if not set(lanes) <= filters.keys():
            raise ValueError("Unknown queue cohort")
        filters = {key: value for key, value in filters.items() if key in lanes}
    if not filters:
        return set()
    queries, args = [], []
    now = time.time()
    for lane, predicate in filters.items():
        queries.append(
            "EXISTS(SELECT 1 FROM jobs j WHERE j." + predicate + " AND ("
            # Expired final attempts/replies need claim's housekeeping, even
            # if another job in that account is active. Never resend a reply.
            "(j.status='running' AND j.lease_until<? AND (j.attempts>=5 OR j.kind='reply')) OR "
            "(j.attempts<5 AND ((j.status='pending' AND j.available_at<=?) OR "
            "(j.status='running' AND j.lease_until<? AND j.kind<>'reply')) AND "
            "NOT EXISTS(SELECT 1 FROM jobs busy WHERE busy.user_id=j.user_id AND busy.id<>j.id "
            "AND busy.status='running' AND busy.lease_until>? AND busy."
            + predicate
            + ")))) AS "
            + lane
        )
        args.extend((now, now + 0.05, now, now))
    with db(read_only=True) as c:
        row = c.execute("SELECT " + ",".join(queries), tuple(args)).fetchone()
    return {lane for lane in filters if row[lane]}


class Wake:
    def __init__(self, monitor):
        self.monitor = monitor
        self.waiting = {}

    async def wait(self, name, lane, event):
        self.waiting[name] = (lane, event)
        try:
            await event.wait()
        finally:
            self.waiting.pop(name, None)

    async def read(self, wanted):
        task = asyncio.create_task(asyncio.to_thread(ready, wanted))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            # A DB thread cannot be cancelled. Settle it before worker shutdown
            # closes the pool, even if another cancellation arrives meanwhile.
            while True:
                try:
                    await asyncio.shield(task)
                    break
                except asyncio.CancelledError:
                    if task.cancelled():
                        break
                except Exception:
                    break
            raise

    async def loop(self):
        while True:
            if not self.waiting:
                await asyncio.sleep(INTERVAL)
                continue
            try:
                wanted = {lane for lane, _ in self.waiting.values()}
                lanes = await self.read(wanted)
                for name, (lane, event) in self.waiting.items():
                    if lane not in wanted:
                        continue
                    # A successful DB observation refreshes idle activity;
                    # outages must age it rather than fabricate healthy polls.
                    with self.monitor.lane(name):
                        activity("idle")
                    if lane in lanes:
                        event.set()
            except Exception as error:
                _log.warning("queue_readiness unavailable type=%s", type(error).__name__)
                await asyncio.sleep(1)
            else:
                interval = (
                    INTERVAL if len(self.waiting) == len(self.monitor.lanes) - 1 else BUSY_INTERVAL
                )
                await asyncio.sleep(interval)
