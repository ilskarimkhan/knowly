"""Read-only readiness report for the opt-in local personal Telegram experiment.

No Telegram connection, credentials, chat data, database writes or keyring entries.
A recognized backend does not prove that an OS vault can read/write credentials.
"""

import importlib.util
import json
import os

from fastapi import HTTPException


def report():
    from app.personal_telegram import OSVault
    from app.runtime import node_role

    dependencies = {
        name: importlib.util.find_spec(name) is not None for name in ("telethon", "keyring")
    }
    if not dependencies["keyring"]:
        vault = "missing_dependency"
    else:
        try:
            OSVault("preflight-no-credential-access")
            vault = "recognized_backend_not_tested"
        except HTTPException:
            vault = "unsupported_or_unavailable"
    role = node_role()
    return {
        "dependencies": dependencies,
        "vault": vault,
        "device_role": role == "device",
        "local_auth": os.getenv("KNOWLY_AUTH_MODE", "local") == "local",
        "experiment_enabled": os.getenv("KNOWLY_PERSONAL_QR_EXPERIMENT") == "1",
        "network_contacted": False,
        "credential_storage_tested": False,
        "live_telegram_tested": False,
        "note": "Requires loopback-only local runtime, adult profile and separate platform/rights assessment.",
    }


def main():
    print(json.dumps(report(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
