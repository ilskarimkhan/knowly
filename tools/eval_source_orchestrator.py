"""Isolated replay of synthetic predictions through source-message extraction."""

import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError

from app.agent import proposal_view
from app.ai import check_pre_wire_guards
from app.db import db
from app.models import Extraction, Schedule
from app.provenance import add_origins
from app.service import extract_message, save_schedule


async def replay_case(case, raw, path, capture_request=False):
    os.environ["KNOWLY_DB"] = str(path)
    user, source, message = str(uuid4()), str(uuid4()), str(uuid4())
    with db(write=True) as c:
        c.execute(
            "INSERT INTO users VALUES(?,?)", (user, hashlib.sha256(user.encode()).hexdigest())
        )
        c.execute("INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["course"]'))
        c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source, user, "[]"))
        c.execute(
            "INSERT INTO messages VALUES(?,?,?,?,?)",
            (message, user, source, "synthetic", case["text"]),
        )
        c.execute(
            "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
            (message, user, "course", "synthetic", case["occurred_at"], "source"),
        )
        save_schedule(c, user, Schedule(timezone=case["timezone"], available_windows=[]))
        for task in case["existing_tasks"]:
            c.execute(
                "INSERT INTO tasks VALUES(?,?,NULL,?,?,?)",
                (task["id"], user, task["title"], task["duration_minutes"], task["deadline"]),
            )
            c.execute(
                "INSERT INTO task_details VALUES(?,?,?,?,?,?,?)",
                (task["id"], user, task["status"], task["subject"], 0, 1, None),
            )
            add_origins(
                c, user, "task", task["id"], [{"kind": "user", "id": task["id"], "scope": "source"}]
            )
    try:
        prediction = Extraction.model_validate(raw)
    except ValidationError:
        return {"status": "invalid_prediction", "actions": [], "model_calls": 0}

    calls = 0
    captured = None

    async def fixed(*args, **kwargs):
        nonlocal calls, captured
        check_pre_wire_guards()
        calls += 1
        if capture_request:
            captured = {"system": args[3], "payload": args[4], "schema_name": args[2].__name__}
        return prediction

    try:
        with patch("app.service.ai.generate", fixed):
            result = await extract_message(user, message, "ollama")
        actions = []
        with db(read_only=True, initialize=False) as c:
            if result.get("proposal_id"):
                actions = proposal_view(c, user, result["proposal_id"], include_review=False)[
                    "actions"
                ]
            elif result.get("task_id"):
                task = c.execute(
                    "SELECT t.title,t.minutes,t.deadline,e.quote FROM tasks t JOIN source_task_evidence e ON e.task_id=t.id AND e.user_id=t.user_id WHERE t.user_id=? AND t.id=?",
                    (user, result["task_id"]),
                ).fetchone()
                actions = [
                    {
                        "tool": "create_task",
                        "task": {
                            "title": task["title"],
                            "deadline": task["deadline"],
                            "duration_minutes": task["minutes"],
                        },
                        "evidence": task["quote"],
                        "uncertain_fields": [],
                    }
                ]
            for before in case["existing_tasks"]:
                current = c.execute(
                    "SELECT t.title,t.minutes,t.deadline,d.status FROM tasks t JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id WHERE t.id=? AND t.user_id=?",
                    (before["id"], user),
                ).fetchone()
                if not current or (
                    current["title"],
                    current["minutes"],
                    current["deadline"],
                    current["status"],
                ) != (
                    before["title"],
                    before["duration_minutes"],
                    before["deadline"],
                    before["status"],
                ):
                    raise RuntimeError("Replay changed an existing task without confirmation")
        return {
            "status": result["status"],
            "actions": actions,
            "model_calls": calls,
            **({"request": captured} if capture_request else {}),
        }
    except HTTPException as error:
        return {
            "status": "rejected",
            "http_status": error.status_code,
            "actions": [],
            "model_calls": calls,
        }


async def run(request, directory):
    output = {}
    for index, case in enumerate(request["cases"]):
        ident = case["id"]
        if ident not in request["predictions"]:
            output[ident] = {"status": "missing_prediction", "actions": [], "model_calls": 0}
            continue
        output[ident] = await replay_case(
            case,
            request["predictions"][ident],
            directory / f"{index}.sqlite",
            capture_request=request.get("capture_requests") is True,
        )
    return output


def main():
    directory = Path(os.environ.get("KNOWLY_EVAL_TEMP", ""))
    if (
        os.environ.get("KNOWLY_OFFLINE") != "1"
        or os.environ.get("KNOWLY_NODE_ROLE") != "device"
        or os.environ.get("DATABASE_URL")
        or not directory.is_absolute()
        or not directory.is_dir()
        or any(directory.iterdir())
    ):
        raise SystemExit("Replay requires an empty isolated offline temporary directory")
    raw = sys.stdin.buffer.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise SystemExit("Replay input exceeds limit")
    request = json.loads(raw)
    json.dump(asyncio.run(run(request, directory)), sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
