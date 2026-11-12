"""Manage the Knowly phone API/worker from one command (Linux/Termux PRoot)."""

import argparse

try:
    import fcntl
except ImportError:
    fcntl = None
import json
import logging
import logging.handlers
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

API = "http://127.0.0.1:8000/health"
ROLES = ("api", "worker")
READY_SECONDS = 30
STOP_SECONDS = {"api": 8, "worker": 35, "supervisor": 50}


class ServiceError(RuntimeError):
    pass


def private_json(path, value):
    temporary = path.with_suffix(".new")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    if hasattr(os, "fchmod"):
        os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w") as file:
        json.dump(value, file)
    os.replace(temporary, path)


def process_identity(pid):
    """Kernel start time protects against stale/reused PID files; never trust a PID alone."""
    try:
        base = Path("/proc") / str(int(pid))
        fields = (base / "stat").read_text().rsplit(")", 1)[1].split()
        if fields[0] == "Z":
            return None
        location = (base / "cwd").stat()
        executable = (base / "exe").stat()
        return {
            "pid": int(pid),
            "start": fields[19],
            "argv": (base / "cmdline").read_bytes().rstrip(b"\0").decode().split("\0"),
            "cwd": str((base / "cwd").resolve(strict=True)),
            "cwd_device": location.st_dev,
            "cwd_inode": location.st_ino,
            "executable_device": executable.st_dev,
            "executable_inode": executable.st_ino,
        }
    except (OSError, ValueError, IndexError, UnicodeError):
        return None


def same_root(identity, root):
    """Inode identity also works when PRoot exposes native paths in /proc symlinks."""
    try:
        location = root.stat()
        return (
            identity["cwd_device"] == location.st_dev and identity["cwd_inode"] == location.st_ino
        )
    except (OSError, KeyError):
        return False


def matches(saved, root, command):
    actual = process_identity(saved.get("pid", 0)) if isinstance(saved, dict) else None
    return bool(
        actual
        and actual["start"] == saved.get("start")
        and same_root(actual, root)
        and actual["argv"] == command
    )


def stop_process(saved, root, command, timeout=8):
    """Signal only the exact process we recorded, rechecking identity before escalation."""
    if not matches(saved, root, command):
        return False
    if not signal_process(saved, root, command, signal.SIGTERM):
        return False
    deadline = time.monotonic() + timeout
    while matches(saved, root, command) and time.monotonic() < deadline:
        time.sleep(0.1)
    if matches(saved, root, command):
        signal_process(saved, root, command, signal.SIGKILL)
        deadline = time.monotonic() + 2
        while matches(saved, root, command) and time.monotonic() < deadline:
            time.sleep(0.05)
        if matches(saved, root, command):
            raise ServiceError("Процесс Knowly ещё не завершился. Новый экземпляр не запускается.")
    return True


def signal_process(saved, root, command, value):
    descriptor = None
    try:
        if hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"):
            try:
                descriptor = os.pidfd_open(saved["pid"])
            except OSError:
                pass  # Older Android kernels may not support pidfds.
        if not matches(saved, root, command):
            return False
        if descriptor is not None:
            signal.pidfd_send_signal(descriptor, value)
        else:
            os.kill(saved["pid"], value)
        return True
    except ProcessLookupError:
        return False
    finally:
        if descriptor is not None:
            os.close(descriptor)


def health(expected=None):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(API, timeout=1) as response:
            payload = json.load(response)
        return (
            payload.get("status") == "ok"
            and bool(payload.get("version"))
            and payload.get("features", {}).get("telegram_ui") is True
            and (expected is None or payload.get("build_revision") == expected)
        )
    except (OSError, ValueError, urllib.error.URLError):
        return False


def port_busy():
    with socket.socket() as connection:
        connection.settimeout(0.3)
        return connection.connect_ex(("127.0.0.1", 8000)) == 0


class PhoneService:
    def __init__(self, root=None):
        self.root = Path(root or Path(__file__).resolve().parents[1]).resolve()
        self.folder = self.root / "work" / "phone-service"
        self.profile = self.root / ".env.phone.cloud"
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.folder.chmod(0o700)
        self.state_path = self.folder / "state.json"
        self.command_log = self.folder / "update.log"

    def read(self):
        try:
            result = json.loads(self.state_path.read_text())
            return result if isinstance(result, dict) else {}
        except (OSError, ValueError):
            return {}

    @contextmanager
    def lock(self, name="command"):
        fd = os.open(self.folder / (name + ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ServiceError(
                    "Другая команда Knowly уже выполняется. Дождитесь её завершения."
                ) from None
            yield
        finally:
            os.close(fd)

    def command(self, role, python=None, nonce=None):
        executable = python or sys.executable
        if role == "api":
            return [
                executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8000",
            ]
        if role == "worker":
            return [executable, "-m", "app.worker"]
        return [executable, "-m", "tools.phone_service", "--root", str(self.root), "_serve", nonce]

    def supervisor_alive(self, state=None):
        state = state or self.read()
        return matches(
            state.get("supervisor"),
            self.root,
            self.command("supervisor", state.get("python"), state.get("nonce")),
        )

    def environment(self):
        from dotenv import dotenv_values

        if not self.profile.is_file():
            raise ServiceError(
                "В корне проекта отсутствует .env.phone.cloud. Сначала настройте профиль."
            )
        return {
            **os.environ,
            **{
                key: value
                for key, value in dotenv_values(self.profile).items()
                if value is not None
            },
            "KNOWLY_BUILD_REVISION": self.git("rev-parse", "HEAD"),
        }

    def status(self):
        state = self.read()
        alive = self.supervisor_alive(state)
        print("Управление Knowly: " + ("работает" if alive else "остановлено"))
        for role in ROLES:
            current = matches(state.get(role), self.root, self.command(role, state.get("python")))
            print(role.upper() + ": " + ("работает" if current else "остановлен"))
        ready = health(state.get("revision"))
        print("API /health: " + ("OK" if ready else "недоступен или старая версия"))
        print("Приватные журналы: work/phone-service/")
        if state.get("revision"):
            print("Версия кода: " + state["revision"][:12])
        return (
            alive
            and ready
            and all(
                matches(state.get(role), self.root, self.command(role, state.get("python")))
                for role in ROLES
            )
        )

    def takeover(self):
        """Explicit migration only: inspect same-repo command/cwd, not a substring pkill."""
        targets = []
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            identity = process_identity(int(entry.name))
            if not identity or not same_root(identity, self.root):
                continue
            argv = identity["argv"]
            if len(argv) < 3:
                continue
            worker = argv[1:] == ["-m", "app.worker"]
            api = argv[1:4] == ["-m", "uvicorn", "app.main:app"]
            api = api or (
                argv[1] == str(self.root / ".venv" / "bin" / "uvicorn")
                and argv[2] == "app.main:app"
            )
            api = api and "--port" in argv and argv[argv.index("--port") + 1 :] == ["8000"]
            try:
                python = (self.root / ".venv" / "bin" / "python").stat()
                known_python = (
                    identity["executable_device"] == python.st_dev
                    and identity["executable_inode"] == python.st_ino
                )
            except OSError:
                known_python = False
            # A shell/dotenv exec commonly preserves argv[0]='python', not its path.
            if (worker or api) and known_python:
                targets.append(("worker" if worker else "api", identity))
        if port_busy() and not any(role == "api" for role, _ in targets):
            raise ServiceError(
                "Порт 8000 занят процессом вне управления Knowly; он не остановлен. Освободите порт вручную."
            )
        for role, saved in targets:
            stop_process(saved, self.root, saved["argv"], timeout=STOP_SECONDS[role])
        if port_busy():
            raise ServiceError("Порт 8000 всё ещё занят; неизвестные процессы не останавливались.")
        if targets:
            print("Предыдущие процессы этого репозитория безопасно остановлены.")

    def start(self, python=None, take_over=False):
        if not self.profile.is_file():
            raise ServiceError("Не найден .env.phone.cloud; профиль не создаётся автоматически.")
        state = self.read()
        if state.get("blocked"):
            raise ServiceError(
                "Предыдущее обновление остановилось после миграций. Выполните update для безопасного повторного запуска; старый код автоматически не запускается."
            )
        if self.supervisor_alive(state):
            if self.status():
                return
            raise ServiceError(
                "Supervisor работает, но сервисы не готовы. Выполните restart или check."
            )
        # Clean up orphaned children only when their persisted identities still match.
        for role in ROLES:
            stop_process(
                state.get(role),
                self.root,
                self.command(role, state.get("python")),
                timeout=STOP_SECONDS[role],
            )
        if take_over:
            self.takeover()
        if port_busy():
            raise ServiceError(
                "Порт 8000 занят внешним API. Для прежнего API Knowly используйте start --take-over; неизвестный процесс не будет остановлен."
            )
        executable = python or state.get("python") or sys.executable
        nonce = uuid4().hex
        child = subprocess.Popen(
            self.command("supervisor", executable, nonce),
            cwd=self.root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        deadline = time.monotonic() + READY_SECONDS
        while time.monotonic() < deadline:
            state = self.read()
            if child.poll() is not None:
                raise ServiceError(
                    "Supervisor завершился при запуске. Проверьте work/phone-service/supervisor.log."
                )
            if (
                state.get("nonce") == nonce
                and state.get("ready")
                and self.supervisor_alive(state)
                and health(state.get("revision"))
            ):
                print("Knowly запущен: API и worker работают в фоне.")
                print(
                    "При обычном proot-distro login оставьте Ubuntu-сессию открытой. Независимый запуск — через knowly в обычном Termux."
                )
                return
            if state.get("nonce") == nonce and state.get("failed"):
                break
            time.sleep(0.25)
        self.stop()
        raise ServiceError(
            "API/worker не прошли проверку запуска. Приватные журналы: work/phone-service/."
        )

    def stop(self):
        state = self.read()
        stop_process(
            state.get("supervisor"),
            self.root,
            self.command("supervisor", state.get("python"), state.get("nonce")),
            timeout=STOP_SECONDS["supervisor"],
        )
        # A killed/crashed supervisor may have left its exact recorded children behind.
        for role in ROLES:
            stop_process(
                state.get(role),
                self.root,
                self.command(role, state.get("python")),
                timeout=STOP_SECONDS[role],
            )
        print("Управляемые процессы Knowly остановлены. Туннель не изменён.")

    def logger(self, name):
        logger = logging.getLogger("knowly.phone." + name)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        if not logger.handlers:
            fd = os.open(
                self.folder / (name + ".log"), os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600
            )
            os.close(fd)
            handler = logging.handlers.RotatingFileHandler(
                self.folder / (name + ".log"), maxBytes=2 * 1024 * 1024, backupCount=2
            )
            handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
            logger.addHandler(handler)
        return logger

    def serve(self, nonce):
        os.umask(0o077)
        with self.lock("supervisor"):
            exiting = threading.Event()
            signal.signal(signal.SIGTERM, lambda *_: exiting.set())
            signal.signal(signal.SIGINT, lambda *_: exiting.set())
            state = {
                "nonce": nonce,
                "python": sys.executable,
                "supervisor": process_identity(os.getpid()),
                "ready": False,
                "revision": self.git("rev-parse", "HEAD"),
            }
            if not state["supervisor"] or not same_root(state["supervisor"], self.root):
                raise ServiceError("/proc не позволяет подтвердить процесс: сервисы не запущены.")
            children, next_start, failures = {}, {}, {role: 0 for role in ROLES}
            logger = self.logger("supervisor")
            running_since = {}

            def collect(role, stream):
                target = self.logger(role)
                with stream:
                    while line := stream.readline(65536):
                        target.info(line.decode(errors="replace").rstrip())

            try:
                while not exiting.is_set():
                    for role in ROLES:
                        child = children.get(role)
                        if child and child.poll() is not None:
                            failures[role] = (
                                failures[role] + 1
                                if time.monotonic() - running_since[role] < 60
                                else 1
                            )
                            logger.warning(
                                "%s exited (%s); attempt %s", role, child.returncode, failures[role]
                            )
                            del children[role]
                            state.pop(role, None)
                            next_start[role] = time.monotonic() + min(30, 2 ** failures[role])
                        if (
                            role not in children
                            and failures[role] < 5
                            and time.monotonic() >= next_start.get(role, 0)
                        ):
                            child = subprocess.Popen(
                                self.command(role),
                                cwd=self.root,
                                env=self.environment(),
                                stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT,
                                start_new_session=True,
                            )
                            children[role] = child
                            running_since[role] = time.monotonic()
                            for _ in range(20):
                                identity = process_identity(child.pid)
                                if identity:
                                    break
                                time.sleep(0.01)
                            if identity is None:
                                child.terminate()
                                child.wait(timeout=2)
                                raise ServiceError("Нельзя подтвердить запущенный дочерний процесс")
                            state[role] = identity
                            threading.Thread(
                                target=collect, args=(role, child.stdout), daemon=True
                            ).start()
                    stable = all(
                        role in children
                        and children[role].poll() is None
                        and time.monotonic() - running_since[role] >= 1
                        for role in ROLES
                    )
                    state["ready"] = stable and health(state["revision"])
                    state["failed"] = any(value >= 5 for value in failures.values())
                    private_json(self.state_path, state)
                    exiting.wait(1)
            except Exception as error:
                logger.error("Supervisor failed: %s", type(error).__name__)
            finally:
                for role in ROLES:
                    stop_process(
                        state.get(role), self.root, self.command(role), timeout=STOP_SECONDS[role]
                    )
                    if role in children:
                        try:
                            children[role].wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            pass
                state["ready"] = False
                state["stopped"] = True
                private_json(self.state_path, state)

    def run(self, arguments, label, env=None):
        fd = os.open(self.command_log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "ab") as log:
            result = subprocess.run(
                arguments, cwd=self.root, env=env, stdout=log, stderr=subprocess.STDOUT
            )
        if result.returncode:
            raise ServiceError(
                label
                + ": не выполнено. Журнал: work/phone-service/update.log (не публикуйте его целиком)."
            )

    def git(self, *arguments):
        result = subprocess.run(["git", *arguments], cwd=self.root, capture_output=True, text=True)
        if result.returncode:
            raise ServiceError(
                "Git не выполнил проверку репозитория; файлы и процессы не изменены."
            )
        return result.stdout.strip()

    def update(self):
        if self.git("status", "--porcelain"):
            raise ServiceError(
                "Есть незакоммиченные файлы. Обновление остановлено; ваши правки сохранены."
            )
        if self.git("branch", "--show-current") != "main":
            raise ServiceError("Обновление ожидает ветку main; текущая ветка не переключалась.")
        old = self.git("rev-parse", "HEAD")
        state = self.read()
        old_python = state.get("python") or sys.executable
        # Network and dependency preparation happen while the current app keeps running.
        self.run(["git", "fetch", "origin", "main"], "Получение обновления")
        target = self.git("rev-parse", "refs/remotes/origin/main")
        self.git("merge-base", "--is-ancestor", old, target)
        if old == target:
            print("Код уже актуален.")
            if state.get("blocked"):
                executable = state.get("candidate_python") or old_python
                try:
                    self.run(
                        [executable, "-m", "app.migrate"], "Повтор миграций", env=self.environment()
                    )
                    private_json(self.state_path, {**state, "blocked": False})
                    self.start(python=executable)
                except ServiceError:
                    private_json(
                        self.state_path,
                        {**self.read(), "blocked": True, "candidate_python": executable},
                    )
                    raise
                print("Обновление восстановлено. API и worker проверены автоматически.")
                return
            if not self.supervisor_alive():
                self.start(python=old_python)
            return
        changed = self.git("diff", "--name-only", old, target).splitlines()
        executable = old_python
        if "requirements.txt" in changed:
            candidate = self.folder / "venvs" / target
            requirement = self.folder / (target + "-requirements.txt")
            requirement.write_text(self.git("show", target + ":requirements.txt") + "\n")
            requirement.chmod(0o600)
            self.run([old_python, "-m", "venv", str(candidate)], "Подготовка окружения")
            executable = str(candidate / "bin" / "python")
            self.run(
                [executable, "-m", "pip", "install", "-r", str(requirement)],
                "Установка зависимостей",
            )
        if self.git("status", "--porcelain") or self.git("rev-parse", "HEAD") != old:
            raise ServiceError(
                "Файлы изменились во время подготовки. Работающие сервисы не остановлены."
            )
        was_running = self.supervisor_alive(state)
        migrations = any(
            path.startswith("supabase/migrations/") and path.endswith(".sql") for path in changed
        )
        self.stop()
        migrated = False
        try:
            self.run(["git", "merge", "--ff-only", target], "Применение обновления")
            if migrations:
                # After starting DDL we never assume old code is compatible with the schema.
                migrated = True
                self.run([executable, "-m", "app.migrate"], "Миграции", env=self.environment())
            self.start(python=executable)
        except ServiceError:
            if migrated:
                private_json(
                    self.state_path,
                    {**self.read(), "blocked": True, "candidate_python": executable},
                )
                raise ServiceError(
                    "Обновление остановлено после запуска миграций. Автооткат БД не выполнялся; журналы в work/phone-service/. Запуск старого кода заблокирован до проверки совместимости."
                ) from None
            if self.git("status", "--porcelain"):
                raise ServiceError(
                    "Во время обновления появились локальные правки: автоматический откат не выполнен, чтобы их сохранить."
                ) from None
            self.run(["git", "reset", "--keep", old], "Возврат предыдущего кода")
            if was_running:
                self.start(python=old_python)
            raise ServiceError(
                "Новая версия не запустилась. Предыдущий код восстановлен; профиль и старое окружение сохранены."
            ) from None
        print("Обновление завершено. API и worker проверены автоматически.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path)
    parser.add_argument(
        "action", choices=("start", "stop", "status", "restart", "update", "check", "_serve")
    )
    parser.add_argument("nonce", nargs="?")
    parser.add_argument(
        "--take-over",
        action="store_true",
        help="Stop only verified old API/worker from this repository",
    )
    args = parser.parse_args()
    service = PhoneService(args.root)
    try:
        if args.action == "_serve":
            if not args.nonce or len(args.nonce) != 32:
                raise ServiceError("Invalid supervisor request")
            service.serve(args.nonce)
            return
        with service.lock():
            if args.action in ("status", "check"):
                if not service.status():
                    raise SystemExit(1)
            elif args.action == "start":
                service.start(take_over=args.take_over)
            elif args.action == "stop":
                service.stop()
            elif args.action == "restart":
                service.stop()
                service.start(take_over=args.take_over)
            else:
                service.update()
    except (ServiceError, OSError) as error:
        message = (
            str(error)
            if isinstance(error, ServiceError)
            else "Системная ошибка: " + type(error).__name__
        )
        raise SystemExit(message) from None


if __name__ == "__main__":
    main()
