"""Small process-local Postgres pools, reset before reuse across accounts."""

import atexit
import os
import threading
import time
from weakref import WeakKeyDictionary

_pools = {}
_lock = threading.Lock()
_returned = WeakKeyDictionary()


def reset(connection):
    # Prevent SET ROLE, custom settings and temp tables leaking to another account.
    # Auto-prepare is disabled because DISCARD ALL also discards prepared statements.
    connection.autocommit = True
    try:
        connection.execute("DISCARD ALL", prepare=False)
    finally:
        connection.autocommit = False
    with _lock:
        _returned[connection] = time.monotonic()


def check(connection):
    from psycopg_pool import ConnectionPool

    with _lock:
        last = _returned.get(connection)
    if last is not None and time.monotonic() - last > 15:
        ConnectionPool.check_connection(connection)


def pool_size():
    from app.db_policy import number

    return number("KNOWLY_DB_POOL_SIZE", 3, 1, 8, integer=True)


def pool_for(url):
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    from app.db_policy import postgres

    policy = postgres()
    maximum = pool_size()
    key = os.getpid(), url, maximum, policy
    with _lock:
        if key not in _pools:
            _pools[key] = ConnectionPool(
                url,
                min_size=0,
                max_size=maximum,
                num_workers=1,
                timeout=policy.pool_seconds,
                max_idle=60,
                max_lifetime=300,
                kwargs={
                    "row_factory": dict_row,
                    "connect_timeout": policy.connect_seconds,
                    "options": policy.options,
                    "prepare_threshold": None,
                },
                reset=reset,
                check=check,
                name="knowly-db",
                open=True,
            )
        return _pools[key]


def pool_snapshot():
    """Returns non-blocking DB pool and timeout configuration plus active pool stats."""
    from app.db_policy import postgres, sqlite_busy_seconds

    policy = postgres()
    pid = os.getpid()
    with _lock:
        pid_pools = [pool for key, pool in _pools.items() if key[0] == pid]
    stats = []
    for pool in pid_pools:
        try:
            raw_stats = pool.get_stats()
            if isinstance(raw_stats, dict):
                stats.append({k: v for k, v in raw_stats.items() if isinstance(v, (int, float))})
        except Exception:
            pass
    return {
        "configured_max_size": pool_size(),
        "pool_timeout_seconds": policy.pool_seconds,
        "connect_timeout_seconds": policy.connect_seconds,
        "statement_timeout_ms": policy.statement_ms,
        "lock_timeout_ms": policy.lock_ms,
        "sqlite_busy_timeout_seconds": sqlite_busy_seconds(),
        "active_pools": len(pid_pools),
        "pool_stats": stats,
    }


def close_pools():
    with _lock:
        current = [(key, pool) for key, pool in _pools.items() if key[0] == os.getpid()]
        for key, _ in current:
            del _pools[key]
    for _, pool in current:
        pool.close(timeout=2)


atexit.register(close_pools)
