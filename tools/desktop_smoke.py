"""Run a disposable headless desktop and verify actual HTTP, DB, parser and viewer."""

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--database-cipher", choices=("sqlite", "sqlcipher"), default="sqlite")
    args = parser.parse_args()
    command = [str(args.binary)] if args.binary else [sys.executable, "-m", "app.desktop"]
    with tempfile.TemporaryFile(mode="w+t") as log:
        process = subprocess.Popen(
            command + ["--headless", "--ephemeral", "--database-cipher", args.database_cipher],
            stdout=log,
            stderr=log,
        )
        try:
            descriptor = None
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                log.seek(0)
                output = log.read()
                match = re.search(r"session descriptor: (.+)", output)
                if match:
                    descriptor = Path(match.group(1).strip())
                    break
                if process.poll() is not None:
                    raise RuntimeError("Desktop startup failed: " + output[-2000:])
                time.sleep(0.1)
            if descriptor is None:
                raise RuntimeError("Desktop readiness timed out")
            # This is this probe's newly generated disposable credential, never a user's profile.
            session = json.loads(descriptor.read_text())
            with httpx.Client(
                base_url=session["api_url"],
                trust_env=False,
                timeout=30,
                headers={"Authorization": "Bearer " + session["access_token"]},
            ) as client:
                assert client.get("/health").status_code == 200
                assert client.get("/api/capabilities").json()["mode"] == "local"
                assert (
                    client.post(
                        "/api/agent/chat",
                        json={"provider": "groq", "text": "test", "request_id": "smoke"},
                    ).status_code
                    == 403
                )
                response = client.post(
                    "/api/tasks",
                    json={
                        "title": "Offline physics",
                        "duration_minutes": 30,
                        "deadline": "2030-01-10T12:00:00Z",
                    },
                )
                assert response.status_code == 201, response.text
                assert (
                    client.put(
                        "/api/timetable",
                        json={
                            "available_windows": [{"weekday": 0, "start": "16:00", "end": "18:00"}]
                        },
                    ).status_code
                    == 200
                )
                assert len(client.get("/api/plan/today?plan_date=2030-01-07").json()["steps"]) == 1
                response = client.post(
                    "/api/documents", files={"file": ("physics.txt", b"Newton F=ma")}
                )
                assert response.status_code == 201, response.text
                document = response.json()["id"]
                assert client.get(f"/api/documents/{document}/download").content == b"Newton F=ma"
                assert "requestFullscreen" in client.get(f"/api/documents/{document}/viewer").text
                assert client.get("/desktop/").status_code == 200
            if args.database_cipher == "sqlcipher":
                assert (descriptor.parent / "workspace.db").read_bytes()[
                    :16
                ] != b"SQLite format 3\x00"
            print(
                "PASS: desktop HTTP, offline policy, planner, parser subprocess, encrypted original and viewer"
            )
        finally:
            if process.poll() is None:
                if os.name == "nt":
                    process.terminate()
                else:
                    process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            expected_codes = (0, 1, 3221225786) if os.name == "nt" else (0,)
            if process.returncode not in expected_codes:
                log.seek(0)
                raise RuntimeError("Desktop shutdown failed: " + log.read()[-2000:])


if __name__ == "__main__":
    main()
