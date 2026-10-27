"""Cross-process worker signals. Lease renewal is activity, not model progress."""

import asyncio
import json
import math
import os
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import uuid4

from app.db import db

INTERVAL = 5
HEARTBEAT_TTL = 30
ACTIVITY_TTL = 90
_current = ContextVar("worker_health_lane", default=None)


def deployment():
    value = os.getenv("KNOWLY_DEPLOYMENT_ID", "default")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", value):
        raise RuntimeError("Invalid KNOWLY_DEPLOYMENT_ID")
    return value


def build():
    value = os.getenv("KNOWLY_BUILD_REVISION", "")
    return value if re.fullmatch(r"[0-9a-f]{40}", value) else None


def clock(c):
    return (
        "EXTRACT(EPOCH FROM clock_timestamp())"
        if c.postgres
        else "((julianday('now')-2440587.5)*86400.0)"
    )


class Monitor:
    def __init__(self, concurrency, delivery_concurrency=1):
        if type(delivery_concurrency) is not int or not 1 <= delivery_concurrency <= 4:
            raise ValueError("Delivery slot count must be 1..4")
        self.instance = str(uuid4())
        self.deployment, self.build = deployment(), build()
        self.lock = threading.Lock()
        self.lanes = {
            name: {"seen": None, "state": "starting", "completed": 0, "failed": 0}
            for name in (
                "fast",
                *(f"fast:{i}" for i in range(1, delivery_concurrency)),
                "service",
                "watch",
                *(f"compute:{i}" for i in range(concurrency)),
            )
        }

    @contextmanager
    def lane(self, name):
        token = _current.set((self, name))
        try:
            yield
        finally:
            _current.reset(token)

    def snapshot(self):
        now = time.monotonic()
        with self.lock:
            return {
                "lanes": {
                    name: {
                        "age": max(0, now - value["seen"]) if value["seen"] is not None else None,
                        "state": value["state"],
                        "completed": value["completed"],
                        "failed": value["failed"],
                    }
                    for name, value in self.lanes.items()
                }
            }


def activity(state):
    current = _current.get()
    if current is None:
        return
    monitor, name = current
    with monitor.lock:
        item = monitor.lanes[name]
        item.update(seen=time.monotonic(), state=state)
        if state in ("completed", "failed"):
            item[state] += 1


def publish(monitor, stopped=False):
    with db(write=True) as c:
        now = clock(c)
        c.execute(
            "INSERT INTO worker_heartbeats(deployment_id,instance_id,build_revision,started_at,seen_at,stopped,progress) "
            f"VALUES(?,?,?,{now},{now},?,?) ON CONFLICT(deployment_id,instance_id) DO UPDATE SET "
            "seen_at=excluded.seen_at,stopped=excluded.stopped,progress=excluded.progress "
            + ("" if stopped else "WHERE worker_heartbeats.stopped=0"),
            (
                monitor.deployment,
                monitor.instance,
                monitor.build,
                int(stopped),
                json.dumps(monitor.snapshot()),
            ),
        )
        c.execute(f"DELETE FROM worker_heartbeats WHERE seen_at<{now}-86400")


async def report(monitor):
    while True:
        try:
            await asyncio.to_thread(publish, monitor)
        except Exception:
            # A DB outage must age this signal, never manufacture a successful beat.
            pass
        await asyncio.sleep(INTERVAL)


def status(c):
    rows = c.execute(
        f"SELECT build_revision,seen_at,stopped,substr(progress,1,8193) AS progress,{clock(c)} AS now FROM worker_heartbeats "
        "WHERE deployment_id=? ORDER BY seen_at DESC LIMIT 129",
        (deployment(),),
    ).fetchall()
    counts = {name: 0 for name in ("ready", "degraded", "stale", "stopped", "wrong_build")}
    selected = None
    selected_ready = False
    for row in rows[:128]:
        age = float(row["now"]) - row["seen_at"]
        state, lanes = "degraded", {}
        if row["stopped"]:
            state = "stopped"
        elif build() is not None and row["build_revision"] != build():
            state = "wrong_build"
        elif not math.isfinite(age) or age < -5 or age > HEARTBEAT_TTL:
            state = "stale"
        else:
            try:
                if len(row["progress"]) > 8192:
                    raise ValueError()
                source = json.loads(row["progress"])["lanes"]
                expected = {"fast", "service", "watch"}
                computes = [name for name in source if re.fullmatch(r"compute:[0-3]", name)]
                deliveries = [name for name in source if re.fullmatch(r"fast:[1-3]", name)]
                if (
                    not 1 <= len(computes) <= 4
                    or set(source) != expected | set(computes) | set(deliveries)
                    or set(computes) != {f"compute:{i}" for i in range(len(computes))}
                    or set(deliveries) != {f"fast:{i}" for i in range(1, len(deliveries) + 1)}
                ):
                    raise ValueError()
                for name, value in source.items():
                    saved_age = value["age"]
                    elapsed = max(0, age) + saved_age if type(saved_age) in (int, float) else None
                    if elapsed is not None and (not math.isfinite(elapsed) or saved_age < 0):
                        raise ValueError()
                    if any(
                        type(value[field]) is not int or value[field] < 0
                        for field in ("completed", "failed")
                    ):
                        raise ValueError()
                    lanes[name] = {
                        "completed": value["completed"],
                        "failed": value["failed"],
                        "activity_age_seconds": round(elapsed, 1) if elapsed is not None else None,
                        "state": value["state"]
                        if value["state"]
                        in ("starting", "idle", "claimed", "lease", "completed", "failed", "poll")
                        else "unknown",
                    }
                if all(
                    item["activity_age_seconds"] is not None
                    and item["activity_age_seconds"] <= ACTIVITY_TTL
                    and item["state"] not in ("starting", "unknown")
                    for item in lanes.values()
                ):
                    state = "ready"
            except (ValueError, KeyError, TypeError, AttributeError):
                lanes = {}
        counts[state] += 1
        if selected is None or (state == "ready" and not selected_ready):
            selected = {
                "heartbeat_age_seconds": round(max(0, age), 1) if math.isfinite(age) else None,
                "lanes": lanes,
            }
            selected_ready = state == "ready"
    return {
        "status": "ready" if counts["ready"] else "unavailable",
        "instances": counts,
        "latest": selected,
        "truncated": len(rows) > 128,
        "heartbeat_ttl_seconds": HEARTBEAT_TTL,
        "activity_ttl_seconds": ACTIVITY_TTL,
        "scope": "deployment_and_build",
    }
