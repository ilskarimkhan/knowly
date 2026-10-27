"""Bounded process timings. No SQL, parameters, user IDs or exception messages."""

import math
import threading
import time
from collections import deque

NAMES = (
    "pool_wait",
    "sql_execute",
    "sql_script",
    "sqlite_write_wait",
    "db_transaction",
    "telegram_read_batch",
)
ERRORS = ("DB_POOL_TIMEOUT", "DB_QUERY_TIMEOUT", "DB_LOCK_TIMEOUT", "DB_SQLITE_BUSY")
TTL = 600
CAPACITY = 256
_lock = threading.Lock()
_samples = {name: deque(maxlen=CAPACITY) for name in NAMES}
_errors = {name: 0 for name in ERRORS}


def record(name, started, failed=False):
    if name not in _samples:
        raise ValueError("Unknown database metric")
    now = time.monotonic()
    elapsed = max(0, (now - started) * 1000)
    with _lock:
        _samples[name].append((now, elapsed, bool(failed)))


def error(code):
    if code not in _errors:
        raise ValueError("Unknown database error metric")
    with _lock:
        _errors[code] += 1


def snapshot():
    now = time.monotonic()
    with _lock:
        rows = {}
        for name, samples in _samples.items():
            while samples and samples[0][0] < now - TTL:
                samples.popleft()
            values = sorted(value for _, value, _ in samples)
            rows[name] = {
                "count": len(values),
                "failed": sum(failed for _, _, failed in samples),
                "p50_ms": round(values[math.ceil(len(values) * 0.5) - 1], 1) if values else None,
                "p95_ms": round(values[math.ceil(len(values) * 0.95) - 1], 1) if values else None,
                "max_ms": round(values[-1], 1) if values else None,
            }
        return {
            "scope": "api_process",
            "retention_seconds": TTL,
            "max_samples_per_metric": CAPACITY,
            "timings": rows,
            "timeout_errors_since_process_start": dict(_errors),
        }
