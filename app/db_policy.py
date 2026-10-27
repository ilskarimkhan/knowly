"""Finite database budgets; zero never disables a safety timeout."""

import math
import os
from dataclasses import dataclass


def number(name, default, minimum, maximum, integer=False):
    try:
        value = (int if integer else float)(os.getenv(name, str(default)))
        if not math.isfinite(value) or not minimum <= value <= maximum:
            raise ValueError()
        return value
    except ValueError:
        raise RuntimeError("Invalid database timeout configuration: " + name) from None


@dataclass(frozen=True)
class Policy:
    pool_seconds: float
    connect_seconds: int
    statement_ms: int
    lock_ms: int

    @property
    def options(self):
        return (
            "-c search_path=public,extensions "
            f"-c statement_timeout={self.statement_ms} -c lock_timeout={self.lock_ms}"
        )


def postgres():
    policy = Policy(
        number("KNOWLY_DB_POOL_TIMEOUT_SECONDS", 3, 0.1, 30),
        number("KNOWLY_DB_CONNECT_TIMEOUT_SECONDS", 5, 1, 30, True),
        number("KNOWLY_DB_STATEMENT_TIMEOUT_MS", 15000, 100, 120000, True),
        number("KNOWLY_DB_LOCK_TIMEOUT_MS", 3000, 50, 30000, True),
    )
    if policy.lock_ms >= policy.statement_ms:
        raise RuntimeError("Database lock timeout must be shorter than statement timeout")
    return policy


def sqlite_busy_seconds():
    return number("KNOWLY_SQLITE_BUSY_TIMEOUT_SECONDS", 3, 0.05, 30)
