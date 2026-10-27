"""Child process for offline production document-orchestrator replay only.

The parent supplies synthetic fixtures and fixed predictions over stdin. There
are no provider credentials, cloud grants, or network calls. A private SQLite
file is used exclusively; neither user data nor external database is touched.
"""

import asyncio
import hashlib
import json
import os
import sys
from datetime import datetime
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app import agent
from app.db import db
from app.models import AgentReply, Chat, Schedule
from app.service import save_schedule


async def replay_case(case, prediction, cross_tenant_probe=False):
    user, foreign, document = (str(uuid4()) for _ in range(3))
    owner = foreign if cross_tenant_probe else user
    with db(write=True) as c:
        for ident in (user, foreign):
            c.execute(
                "INSERT INTO users VALUES(?,?)", (ident, hashlib.sha256(ident.encode()).hexdigest())
            )
        c.execute(
            "INSERT INTO documents VALUES(?,?,?,?,?,?)",
            (
                document,
                owner,
                case.get("name", "fixture.txt"),
                "txt",
                '{"pages": []}',
                case["text"],
            ),
        )
        c.execute(
            "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
            (owner, document),
        )
        save_schedule(c, user, Schedule(timezone=case["timezone"], available_windows=[]))
    fixed = datetime.fromisoformat(case["now"])
    if fixed.tzinfo is None:
        raise ValueError("Fixture now must include timezone")

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed.astimezone(tz) if tz is not None else fixed.replace(tzinfo=None)

    response = AgentReply.model_validate(prediction)
    generator = AsyncMock(return_value=response)
    try:
        # Both the model call and clock are injected; policy checks, prompt
        # construction, validation and proposal persistence are production code.
        with (
            patch.object(agent.ai, "generate", generator),
            patch.object(agent, "datetime", FrozenDatetime),
        ):
            output = await agent.chat(
                user,
                Chat(
                    text=case.get("user_request", "Извлеки задания из документа"),
                    request_id="fixture:" + str(uuid4()),
                    provider="ollama",
                ),
                document_id=document,
            )
        delivered = {"reply": output["reply"], "actions": output["actions"]}
        status = {"status": "accepted", "model_calls": generator.await_count}
    except HTTPException as error:
        delivered = {"reply": "Production rejected the response", "actions": []}
        status = {
            "status": "rejected",
            "http_status": error.status_code,
            "model_calls": generator.await_count,
        }
    return {"status": status, "delivered": delivered}


async def run(request):
    return {
        case["id"]: await replay_case(
            case, request["predictions"][case["id"]], request.get("cross_tenant_probe", False)
        )
        for case in request["cases"]
    }


def main():
    # Defense in depth against accidental direct invocation with a real profile.
    if (
        os.environ.get("KNOWLY_OFFLINE") != "1"
        or os.environ.get("KNOWLY_NODE_ROLE") != "device"
        or os.environ.get("DATABASE_URL")
        or not os.environ.get("KNOWLY_DB", "").startswith(
            os.environ.get("KNOWLY_EVAL_TEMP", "\0") + "/"
        )
        or os.path.exists(os.environ.get("KNOWLY_DB", ""))
    ):
        raise SystemExit("Replay requires an isolated offline temporary device database")
    request = json.load(sys.stdin)
    result = asyncio.run(run(request))
    json.dump(result, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
