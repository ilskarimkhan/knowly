"""Admission reflects running threads, including after request cancellation."""

import asyncio
import os
import threading
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.blocking import run, snapshot


class BlockingCapacity(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_BLOCKING_CONCURRENCY": "1",
                "KNOWLY_BLOCKING_MAX_WAITERS": "1",
                "KNOWLY_BLOCKING_WAIT_SECONDS": "0.05",
            },
        )
        self.env.start()
        self.release = threading.Event()
        self.started = asyncio.Event()
        self.loop = asyncio.get_running_loop()
        self.tasks = []

    async def asyncTearDown(self):
        self.release.set()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        # Wait for the physical work, even when its original waiter was cancelled.
        for _ in range(100):
            if snapshot()["active"] == 0:
                break
            await asyncio.sleep(0.01)
        self.assertEqual(snapshot()["active"], 0)
        self.env.stop()

    def blocked(self):
        self.loop.call_soon_threadsafe(self.started.set)
        if not self.release.wait(3):
            raise AssertionError("Work watchdog expired")
        return 42

    async def occupy(self):
        task = asyncio.create_task(run(self.blocked))
        self.tasks.append(task)
        await asyncio.wait_for(self.started.wait(), 1)
        return task

    async def test_cancelled_request_keeps_thread_slot_and_timeout_never_submits(self):
        task = await self.occupy()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(snapshot()["active"], 1)
        submitted = []
        with self.assertRaises(HTTPException) as caught:
            await run(lambda: submitted.append(True))
        self.assertEqual(caught.exception.status_code, 503)
        self.assertEqual(caught.exception.headers["Retry-After"], "1")
        self.assertEqual(submitted, [])
        self.release.set()
        for _ in range(100):
            if snapshot()["active"] == 0:
                break
            await asyncio.sleep(0.01)
        self.assertEqual(await run(lambda: 7), 7)

    async def test_waiter_limit_and_cancelled_queue_do_not_execute_work(self):
        await self.occupy()
        submitted = []
        queued = asyncio.create_task(run(lambda: submitted.append("queued")))
        self.tasks.append(queued)
        for _ in range(100):
            if snapshot()["waiting"] == 1:
                break
            await asyncio.sleep(0)
        with self.assertRaises(HTTPException):
            await run(lambda: submitted.append("rejected"))
        queued.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await queued
        self.release.set()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.assertEqual(submitted, [])
        self.assertEqual(snapshot()["waiting"], 0)

    async def test_sync_failure_releases_capacity(self):
        def fail():
            raise ValueError("expected")

        with self.assertRaisesRegex(ValueError, "expected"):
            await run(fail)
        self.assertEqual(await run(lambda: "ok"), "ok")
        self.assertEqual(snapshot()["active"], 0)
