"""Only confirmed timeout/lock errors become retryable, with no raw DB details."""

import sqlite3

from fastapi import HTTPException
from psycopg.errors import LockNotAvailable, QueryCanceled
from psycopg_pool import PoolTimeout

from app import db_metrics


def unavailable(error):
    code = None
    if isinstance(error, PoolTimeout):
        code = "DB_POOL_TIMEOUT"
    elif isinstance(error, QueryCanceled):
        code = "DB_QUERY_TIMEOUT"
    elif isinstance(error, LockNotAvailable):
        code = "DB_LOCK_TIMEOUT"
    else:
        number = getattr(error, "sqlite_errorcode", None)
        if isinstance(number, int) and number & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            code = "DB_SQLITE_BUSY"
        elif (
            type(error).__module__.startswith("sqlcipher3")
            and type(error).__name__ == "OperationalError"
            and str(error) in ("database is locked", "database table is locked")
        ):
            code = "DB_SQLITE_BUSY"
    if code is not None:
        db_metrics.error(code)
        return HTTPException(503, {"code": code}, headers={"Retry-After": "1"})
    return None
