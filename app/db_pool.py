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


def pool_for(url):
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    from app.db_policy import postgres

    policy = postgres()
    maximum = max(1, min(8, int(os.getenv("KNOWLY_DB_POOL_SIZE", "3"))))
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


def close_pools():
    with _lock:
        current = [(key, pool) for key, pool in _pools.items() if key[0] == os.getpid()]
        for key, _ in current:
            del _pools[key]
    for _, pool in current:
        pool.close(timeout=2)


atexit.register(close_pools)
