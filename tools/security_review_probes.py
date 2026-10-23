"""Non-destructive audit probes for commit adbb93b.
These assertions document vulnerabilities, not desired future behavior.
Only temporary databases, synthetic content and mocked provider calls are used.
Run from repository root: python tools/security_review_probes.py
"""

import asyncio
import base64
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx
from cryptography.fernet import Fernet

from app.connectors import _BOT_KEYS, verify_bot_activity
from app.db import db
from app.main import app
from app.models import Drill, Message, Slide, StudyPack
from app.security import scrub
from app.service import ingest_message, process_attachment, study_pack


async def run():
    results = []
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.dict(
            os.environ,
            {
                "KNOWLY_DB": directory + "/db",
                "KNOWLY_FILE_ROOT": directory + "/files",
                "DATABASE_URL": "",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_STORAGE": "local",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                "KNOWLY_AUDIT_CANARY": "synthetic-canary-not-a-real-secret",
            },
        ),
    ):
        user = str(uuid4())
        with db() as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (user, hashlib.sha256(b"audit-only-token").hexdigest()),
            )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://audit",
            headers={"Authorization": "Bearer audit-only-token"},
        ) as client:
            source = (
                await client.post(
                    "/api/sources", json={"platform": "telegram", "allowed_channels": ["school"]}
                )
            ).json()["id"]
            await client.put(
                f"/api/sources/{source}/credentials",
                json={"bot_token": "audit-fake", "webhook_secret": "s" * 32},
            )
            code = (await client.post(f"/api/sources/{source}/link-code")).json()["code"]
            await client.put(
                f"/api/sources/{source}", json={"allowed_channels": ["school"], "enabled": False}
            )
            payload = {
                "update_id": 1,
                "message": {
                    "message_id": 1,
                    "date": 1700000000,
                    "from": {"id": 123, "is_bot": False},
                    "chat": {"id": 123, "type": "private"},
                    "text": "/start " + code,
                },
            }
            response = await client.post(
                f"/hooks/telegram/{source}",
                json=payload,
                headers={"x-telegram-bot-api-secret-token": "s" * 32},
            )
            with db() as c:
                enabled = c.execute(
                    "SELECT enabled FROM source_options WHERE source_id=?", (source,)
                ).fetchone()["enabled"]
            assert enabled == 1 and response.json()["results"][0]["status"] == "linked"
            results.append(
                {
                    "id": "S04",
                    "finding": "unexpired link code re-enables disabled source",
                    "reproduced": True,
                }
            )
            # Ingest a synthetic attachment, then revoke the source.
            item = ingest_message(
                source,
                Message(
                    event_id="file",
                    channel_id="school",
                    text="Physics",
                    attachments=[{"file_id": "synthetic-file", "filename": "file.txt"}],
                ),
                user,
            )
            with db() as c:
                job = c.execute("SELECT payload FROM jobs WHERE id=?", (item["job_id"],)).fetchone()
            with patch(
                "app.connectors.download_attachment",
                AsyncMock(return_value=b"Physics: confidential-lesson-marker"),
            ):
                await process_attachment(user, json.loads(job["payload"]))
            await client.put(
                f"/api/sources/{source}", json={"allowed_channels": [], "enabled": False}
            )
            task = (
                await client.post(
                    "/api/tasks",
                    json={
                        "title": "Physics",
                        "duration_minutes": 30,
                        "deadline": "2030-01-01T12:00:00Z",
                    },
                )
            ).json()["id"]
            pack = StudyPack(
                title="Physics",
                summary="summary",
                slides=[Slide(title="Physics", bullets=["bullet"])],
                drills=[
                    Drill(id="q", question="q", options=["a", "b"], answer_index=0, explanation="e")
                ],
            )
            capture = AsyncMock(return_value=pack)
            with patch("app.service.ai.generate", capture):
                await study_pack(user, task, "groq")
            context = capture.await_args.args[4]
            assert "confidential-lesson-marker" in json.dumps(context)
            results.append(
                {
                    "id": "S03",
                    "finding": "revoked source content remains eligible for a later AI study request",
                    "reproduced": True,
                }
            )
            # A failed DB transaction does not remove an already stored original.
            orphan_source = (
                await client.post(
                    "/api/sources", json={"platform": "telegram", "allowed_channels": ["school"]}
                )
            ).json()["id"]
            await client.put(
                f"/api/sources/{orphan_source}/credentials",
                json={"bot_token": "audit-fake", "webhook_secret": "s" * 32},
            )
            msg = ingest_message(
                orphan_source,
                Message(
                    event_id="orphan",
                    channel_id="school",
                    text="File",
                    attachments=[{"file_id": "file", "filename": "orphan.txt"}],
                ),
                user,
            )
            with db() as c:
                payload = json.loads(
                    c.execute("SELECT payload FROM jobs WHERE id=?", (msg["job_id"],)).fetchone()[
                        "payload"
                    ]
                )
            from app.documents import store_original

            async def revoke_during_store(*args):
                await store_original(*args)
                await client.put(
                    f"/api/sources/{orphan_source}", json={"allowed_channels": [], "enabled": False}
                )

            with (
                patch(
                    "app.connectors.download_attachment",
                    AsyncMock(return_value=b"orphan-synthetic-marker"),
                ),
                patch("app.documents.store_original", new=revoke_during_store),
            ):
                outcome = await process_attachment(user, payload)
            assert outcome["status"] == "discarded"
            assert any(
                p.read_bytes() == b"orphan-synthetic-marker"
                for p in Path(directory + "/files").rglob("original.txt")
            )
            results.append(
                {
                    "id": "S07",
                    "finding": "permission revocation during processing leaves an untracked original file",
                    "reproduced": True,
                }
            )
        # Only synthetic data is tested; this is not an anonymization guarantee.
        test_pii = "Иван Петров, ИИН 123456789012, пароль SuperSecret123!"
        assert scrub(test_pii) == test_pii
        results.append(
            {
                "id": "S06",
                "finding": "names, national identifiers and passwords survive scrubber",
                "reproduced": True,
            }
        )

        # Existing TTL does not throttle unknown key IDs before JWT signature verification.
        def b64(data):
            return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

        token = b64({"alg": "RS256", "kid": "synthetic-unknown"}) + "." + b64({}) + ".AA"

        async def key_provider(method, url, **kwargs):
            if url.endswith("openidconfiguration"):
                return {"jwks_uri": "https://login.botframework.com/v1/.well-known/keys"}
            return {"keys": []}

        old = _BOT_KEYS.copy()
        _BOT_KEYS.update(keys=[], expires=time.time() + 3600)
        try:
            with patch(
                "app.connectors.request_json", AsyncMock(side_effect=key_provider)
            ) as network:
                for _ in range(3):
                    try:
                        await verify_bot_activity(
                            "Bearer " + token, {"channelId": "msteams"}, {"client_id": "test"}
                        )
                    except Exception:
                        pass
                assert network.await_count == 6
            results.append(
                {
                    "id": "S10",
                    "finding": "three invalid JWTs caused six attempted metadata/JWKS fetches (mocked)",
                    "reproduced": True,
                }
            )
        finally:
            _BOT_KEYS.update(old)
        # The pinned JWT parser can raise an uncaught exception on a small nested header.
        raw = b'{"alg":"RS256","x":' + b"[" * 1500 + b"0" + b"]" * 1500 + b"}"
        nested = base64.urlsafe_b64encode(raw).rstrip(b"=").decode() + ".e30.AA"
        unhandled = False
        with patch("app.connectors.request_json", AsyncMock(side_effect=key_provider)):
            try:
                await verify_bot_activity(
                    "Bearer " + nested, {"channelId": "msteams"}, {"client_id": "test"}
                )
            except RecursionError:
                unhandled = True
            except Exception:
                pass
        results.append(
            {
                "id": "X01",
                "finding": "attempt to reproduce nested-header RecursionError; false means not reproduced",
                "reproduced": unhandled,
            }
        )
        # Verify no env allowlist is supplied to Popen; do not inspect actual secrets.
        import ast

        tree = ast.parse(Path("app/documents.py").read_text())
        calls = [
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "Popen"
        ]
        assert calls and all("env" not in {k.arg for k in call.keywords} for call in calls)
        results.append(
            {
                "id": "S02",
                "finding": "parser Popen inherits parent environment; no secret values inspected",
                "reproduced": True,
                "method": "AST inspection",
            }
        )
    return {
        "audited_commit": "adbb93b875342882d09060ffb41ffd4bffa33363",
        "network_calls_to_providers": 0,
        "results": results,
    }


if __name__ == "__main__":
    report = asyncio.run(run())
    Path("docs/reviews/probes-2026-10-23.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
