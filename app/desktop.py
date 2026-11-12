"""Native launcher and loopback API. Frontend assets are supplied by the frontend team."""

import argparse
import hashlib
import json
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from uuid import uuid4


def data_directory():
    if sys.platform == "win32":
        return Path(os.getenv("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "Knowly"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Knowly"
    return Path(os.getenv("XDG_DATA_HOME", str(Path.home() / ".local/share"))) / "knowly"


def profile(root, ephemeral=False, cipher="sqlite"):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    root.chmod(0o700)
    metadata = root / "profile.json"
    if (
        metadata.exists()
        and json.loads(metadata.read_text()).get("database_cipher", "sqlite") != cipher
    ):
        raise SystemExit(
            "Use a new profile directory for a different database cipher; automatic migration is disabled"
        )
    service = "knowly:" + hashlib.sha256(str(root.resolve()).encode()).hexdigest()
    if ephemeral:
        credentials = None
    else:
        try:
            import keyring

            credentials = keyring.get_password(service, "local-profile")
        except Exception:
            raise SystemExit(
                "An OS credential store is required. Configure keyring or use --ephemeral for a disposable session."
            ) from None
    if credentials:
        credentials = json.loads(credentials)
    else:
        if metadata.exists():
            raise SystemExit(
                "Profile credentials are missing; restore the OS credential store instead of replacing keys."
            )
        from cryptography.fernet import Fernet

        credentials = {"token": secrets.token_urlsafe(32), "key": Fernet.generate_key().decode()}
        if not ephemeral:
            try:
                keyring.set_password(service, "local-profile", json.dumps(credentials))
            except Exception:
                raise SystemExit("OS credential store could not save the local profile") from None
    if not metadata.exists():
        metadata.write_text(json.dumps({"user_id": str(uuid4()), "database_cipher": cipher}))
        metadata.chmod(0o600)
    user = json.loads(metadata.read_text())["user_id"]
    return user, credentials


def main(argv=None):
    parser = argparse.ArgumentParser(description="Knowly local desktop runtime")
    parser.add_argument("--mode", choices=("local", "hybrid", "cloud"), default="local")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument(
        "--frontend", type=Path, help="Directory containing the separately built frontend"
    )
    parser.add_argument("--headless", action="store_true")
    parser.add_argument(
        "--ephemeral", action="store_true", help="Disposable profile, never existing user data"
    )
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--database-cipher", choices=("sqlite", "sqlcipher"), default="sqlite")
    parser.add_argument(
        "--personal-telegram-experiment",
        action="store_true",
        help="Enable the local-only, opt-in personal Telegram experiment",
    )
    args = parser.parse_args(argv)
    if args.personal_telegram_experiment:
        os.environ["KNOWLY_PERSONAL_QR_EXPERIMENT"] = "1"
    if args.ephemeral and args.data_dir:
        parser.error("--ephemeral creates its own disposable directory")
    temporary = tempfile.TemporaryDirectory(prefix="knowly-desktop-") if args.ephemeral else None
    root = Path(temporary.name) if temporary else (args.data_dir or data_directory())
    user, credentials = profile(root, args.ephemeral, args.database_cipher)
    os.environ.update(
        {
            "KNOWLY_NODE_ROLE": "device",
            "KNOWLY_MODE": args.mode,
            "KNOWLY_AUTH_MODE": "local",
            "KNOWLY_DB": str(root / "workspace.db"),
            "KNOWLY_FILE_ROOT": str(root / "files"),
            "KNOWLY_ENCRYPTION_KEY": credentials["key"],
            "KNOWLY_STORAGE": "local",
            "KNOWLY_SQLITE_CIPHER": args.database_cipher,
        }
    )
    # Do not load .env automatically or inherit a server DB/storage identity into this node.
    os.environ.pop("DATABASE_URL", None)
    sock = socket.socket()
    sock.bind(("127.0.0.1", args.port))
    port = sock.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    os.environ["KNOWLY_CORS_ORIGINS"] = origin

    import asyncio

    import uvicorn
    from fastapi.staticfiles import StaticFiles
    from starlette.middleware.trustedhost import TrustedHostMiddleware

    from app.db import db
    from app.main import app
    from app.worker import loop

    with db(write=True) as c:
        c.execute(
            "INSERT INTO users VALUES(?,?) ON CONFLICT(id) DO UPDATE SET token_hash=excluded.token_hash",
            (user, hashlib.sha256(credentials["token"].encode()).hexdigest()),
        )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])
    frontend = args.frontend or Path(__file__).parent / "desktop_assets"
    if not (frontend / "index.html").is_file():
        raise SystemExit("Frontend directory must contain index.html")
    app.mount("/desktop", StaticFiles(directory=frontend, html=True), name="desktop")
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))

    async def serve():
        worker = asyncio.create_task(loop())
        try:
            await server.serve(sockets=[sock])
        finally:
            worker.cancel()
            try:
                await worker
            except asyncio.CancelledError:
                pass

    thread = threading.Thread(target=lambda: asyncio.run(serve()), daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise SystemExit("Local server could not start")
        time.sleep(0.05)
    session = None
    if args.headless:
        session = root / "session.json"
        session.write_text(
            json.dumps({"api_url": origin, "user_id": user, "access_token": credentials["token"]})
        )
        session.chmod(0o600)
        print("Knowly ready at", origin, "— session descriptor:", session, flush=True)
    else:
        print("Knowly ready at", origin, flush=True)
    try:
        if args.headless:
            while thread.is_alive():
                thread.join(0.5)
        else:
            try:
                import webview
            except ImportError:
                raise SystemExit("Install requirements-desktop.txt, or use --headless") from None

            class Bridge:
                def bootstrap(self):
                    if not window.get_current_url().startswith(origin + "/desktop/"):
                        return None
                    return {
                        "api_url": origin,
                        "access_token": credentials["token"],
                        "user_id": user,
                    }

                def fullscreen(self):
                    if window.get_current_url().startswith(origin + "/desktop/"):
                        window.toggle_fullscreen()

            window = webview.create_window(
                "Knowly", origin + "/desktop/", js_api=Bridge(), width=1200, height=800
            )
            webview.start(private_mode=True)
    except KeyboardInterrupt:
        pass
    finally:
        server.should_exit = True
        thread.join(10)
        if session:
            session.unlink(missing_ok=True)
        sock.close()
        if temporary:
            temporary.cleanup()


if __name__ == "__main__":
    main()
