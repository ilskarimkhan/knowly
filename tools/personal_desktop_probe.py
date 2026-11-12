"""Verify the local personal-source shell against a disposable desktop API.

This does not log in to Telegram, use a real profile, or contact external services.
"""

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
    command = [
        sys.executable,
        "-m",
        "app.desktop",
        "--headless",
        "--ephemeral",
        "--mode",
        "hybrid",
        "--personal-telegram-experiment",
    ]
    descriptor = None
    with tempfile.TemporaryFile(mode="w+t") as log:
        # The probe never inherits a real database, provider identity, or source secret.
        prefixes = ("KNOWLY_", "SUPABASE_", "GROQ_", "GEMINI_", "META_", "OPENAI_", "ANTHROPIC_")
        env = {
            key: value
            for key, value in os.environ.items()
            if key != "DATABASE_URL"
            and not key.startswith(prefixes)
            and not key.endswith(("_TOKEN", "_SECRET", "_API_KEY"))
        }
        options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}
        process = subprocess.Popen(command, stdout=log, stderr=log, env=env, **options)
        try:
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                log.seek(0)
                match = re.search(r"session descriptor: (.+)", log.read())
                if match:
                    descriptor = Path(match.group(1).strip())
                    break
                if process.poll() is not None:
                    raise RuntimeError("Disposable desktop failed to start")
                time.sleep(0.1)
            if descriptor is None:
                raise RuntimeError("Disposable desktop readiness timed out")
            session = json.loads(descriptor.read_text())
            with httpx.Client(base_url=session["api_url"], trust_env=False, timeout=10) as client:
                if client.get("/api/personal/telegram/status").status_code != 401:
                    raise RuntimeError("Unauthenticated personal endpoint must be rejected")
                headers = {"Authorization": "Bearer " + session["access_token"]}
                response = client.get("/api/personal/telegram/status", headers=headers)
                if response.status_code != 200 or response.json().get("state") != "disconnected":
                    raise RuntimeError("Disposable personal session should start disconnected")
                if response.headers.get("cache-control") != "no-store":
                    raise RuntimeError("Personal status must not be cached")
                if (
                    client.get("/api/personal/telegram/qr/matrix", headers=headers).status_code
                    != 404
                ):
                    raise RuntimeError("QR must be unavailable without a session")
                shell = client.get("/desktop/")
                script = client.get("/desktop/personal.js")
                if (
                    shell.status_code != 200
                    or script.status_code != 200
                    or "personal.js" not in shell.text
                ):
                    raise RuntimeError("Personal desktop assets are not served")
            print("PASS: disposable desktop, local auth, disabled QR and personal UI assets")
        finally:
            if process.poll() is None:
                if os.name == "nt":
                    try:
                        process.send_signal(signal.CTRL_BREAK_EVENT)
                    except OSError:
                        process.terminate()
                else:
                    process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            # A terminated Windows process may not clean up its own ephemeral profile.
            if (
                descriptor
                and descriptor.parent.name.startswith("knowly-desktop-")
                and descriptor.parent.parent == Path(tempfile.gettempdir())
            ):
                import shutil

                shutil.rmtree(descriptor.parent, ignore_errors=True)


if __name__ == "__main__":
    main()
