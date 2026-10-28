"""Fail-closed process switch for an operator-controlled isolated restore."""

import os


def locked():
    # A typo must not accidentally unlock a recovery process.
    return os.getenv("KNOWLY_RECOVERY_LOCK", "0") != "0"
