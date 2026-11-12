import contextlib
import io
import json
import os
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import phone_service as phone


@unittest.skipIf(phone.fcntl is None, "phone_service requires fcntl (POSIX / Termux)")
class Processes(unittest.TestCase):
    def test_health_requires_exact_managed_build(self):
        revision = "a" * 40
        payload = {
            "status": "ok",
            "version": "0.3.0",
            "features": {"telegram_ui": True},
            "build_revision": revision,
        }

        class Opener:
            def open(self, url, timeout):
                return io.BytesIO(json.dumps(payload).encode())

        with patch.object(phone.urllib.request, "build_opener", return_value=Opener()):
            self.assertTrue(phone.health(revision))
            self.assertFalse(phone.health("b" * 40))
            payload["build_revision"] = None
            self.assertFalse(phone.health(revision))
            self.assertTrue(phone.health())

    def test_stale_pid_and_foreign_command_never_signal_process(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            command = [
                sys.executable,
                "-c",
                "import time; print('ready', flush=True); time.sleep(30)",
            ]
            child = subprocess.Popen(command, cwd=root, stdout=subprocess.PIPE, text=True)
            try:
                # A readable /proc record alone does not establish that child
                # startup has completed on a loaded runner. Wait for the child.
                self.assertTrue(
                    select.select([child.stdout], [], [], 5)[0], "Child did not become ready"
                )
                self.assertEqual(child.stdout.readline(), "ready\n")
                saved = phone.process_identity(child.pid)
                self.assertTrue(phone.matches(saved, root, command))
                stale = {**saved, "start": "wrong"}
                self.assertFalse(phone.stop_process(stale, root, command, timeout=0))
                self.assertFalse(
                    phone.stop_process(saved, root, [sys.executable, "other"], timeout=0)
                )
                self.assertIsNone(child.poll())
                self.assertTrue(phone.stop_process(saved, root, command, timeout=1))
                child.wait(timeout=2)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
                child.stdout.close()

    def test_lock_and_external_port_fail_without_spawning(self):
        with tempfile.TemporaryDirectory() as folder:
            service = phone.PhoneService(folder)
            service.profile.write_text("PRIVATE_TEST_KEY=private-value\n")
            with service.lock():
                with self.assertRaises(phone.ServiceError):
                    with service.lock():
                        pass
            with (
                patch.object(phone, "port_busy", return_value=True),
                patch.object(phone.subprocess, "Popen") as spawn,
            ):
                with self.assertRaisesRegex(phone.ServiceError, "Порт 8000"):
                    service.start()
                spawn.assert_not_called()

    def test_start_is_idempotent_when_managed_services_are_healthy(self):
        with tempfile.TemporaryDirectory() as folder:
            service = phone.PhoneService(folder)
            service.profile.write_text("PRIVATE_TEST_KEY=private-value\n")
            with (
                patch.object(service, "supervisor_alive", return_value=True),
                patch.object(service, "status", return_value=True),
                patch.object(phone.subprocess, "Popen") as spawn,
            ):
                service.start()
                spawn.assert_not_called()

    def test_takeover_recognizes_bare_python_argv_and_leaves_other_processes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            python = root / ".venv" / "bin" / "python"
            python.parent.mkdir(parents=True)
            python.symlink_to(sys.executable)
            app = root / "app"
            app.mkdir()
            (app / "__init__.py").write_text("")
            (app / "worker.py").write_text("import time; time.sleep(30)\n")
            (root / "uvicorn.py").write_text("import time; time.sleep(30)\n")
            console = python.parent / "uvicorn"
            console.write_text("import time; time.sleep(30)\n")
            commands = [
                ["python", "-m", "app.worker"],
                [
                    "python",
                    "-m",
                    "uvicorn",
                    "app.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "8000",
                ],
                ["python", str(console), "app.main:app", "--host", "127.0.0.1", "--port", "8000"],
                ["python", "-c", "import time; time.sleep(30)"],
            ]
            children = [
                subprocess.Popen(command, executable=sys.executable, cwd=root)
                for command in commands
            ]
            try:
                for child in children:
                    for _ in range(50):
                        if phone.process_identity(child.pid):
                            break
                        time.sleep(0.01)
                with (
                    patch.object(phone, "port_busy", return_value=False),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    phone.PhoneService(root).takeover()
                children[0].wait(timeout=2)
                children[1].wait(timeout=2)
                children[2].wait(timeout=2)
                self.assertIsNone(children[3].poll())
            finally:
                for child in children:
                    if child.poll() is None:
                        child.kill()
                    child.wait()

    def test_process_not_exiting_after_kill_blocks_restart(self):
        with (
            patch.object(phone, "matches", return_value=True),
            patch.object(phone, "signal_process", return_value=True) as send,
            patch.object(phone.time, "monotonic", side_effect=[0, 1, 2, 5]),
        ):
            with self.assertRaisesRegex(phone.ServiceError, "не завершился"):
                phone.stop_process({"pid": 123}, Path("/tmp"), ["known"], timeout=0)
        self.assertEqual(
            [call.args[-1] for call in send.call_args_list], [signal.SIGTERM, signal.SIGKILL]
        )

    def test_supervisor_restarts_failed_child_and_stops_owned_children(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            subprocess.run(
                ["git", "init", "-b", "main", str(root)], check=True, capture_output=True
            )
            subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True)
            subprocess.run(
                ["git", "-C", str(root), "config", "user.email", "test@example.invalid"], check=True
            )
            (root / "seed").write_text("test")
            subprocess.run(["git", "-C", str(root), "add", "seed"], check=True)
            subprocess.run(
                ["git", "-C", str(root), "commit", "-m", "seed"], check=True, capture_output=True
            )
            (root / ".env.phone.cloud").write_text("PRIVATE_TEST_KEY=not-for-output\n")
            module_root = str(Path(phone.__file__).resolve().parents[1])
            script = f"""
import sys
sys.path.insert(0, {module_root!r})
from tools import phone_service as phone
phone.health = lambda expected=None: True
class Fake(phone.PhoneService):
    def command(self, role, python=None, nonce=None):
        if role in phone.ROLES:
            return [sys.executable, '-c', "import time; print('ready', flush=True); time.sleep(60)"]
        return super().command(role, python, nonce)
Fake({str(root)!r}).serve('a' * 32)
"""
            process = subprocess.Popen(
                [sys.executable, "-c", script],
                cwd=root,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            service = phone.PhoneService(root)
            states = []
            try:
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    state = service.read()
                    if state.get("ready"):
                        break
                    if process.poll() is not None:
                        self.fail("Supervisor exited before readiness")
                    time.sleep(0.1)
                else:
                    self.fail("Supervisor did not become ready")
                states.append(state)
                old_worker = state["worker"]["pid"]
                os.kill(old_worker, signal.SIGTERM)
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    state = service.read()
                    if state.get("ready") and state.get("worker", {}).get("pid") != old_worker:
                        break
                    time.sleep(0.1)
                else:
                    self.fail("Worker was not restarted")
                states.append(state)
                self.assertEqual(state["api"]["pid"], states[0]["api"]["pid"])
                if os.name != "nt":
                    self.assertEqual(service.state_path.stat().st_mode & 0o777, 0o600)
                process.terminate()
                process.wait(timeout=5)
                for role in phone.ROLES:
                    self.assertIsNone(phone.process_identity(state[role]["pid"]))
                self.assertNotIn("not-for-output", (service.folder / "supervisor.log").read_text())
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                for state in states:
                    for role in phone.ROLES:
                        saved = state.get(role)
                        if saved:
                            phone.stop_process(saved, root, saved["argv"], timeout=0.1)


@unittest.skipIf(phone.fcntl is None, "phone_service requires fcntl (POSIX / Termux)")
class Updates(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        self.remote, self.root, self.publisher = (
            self.folder / name for name in ("origin.git", "phone", "publisher")
        )
        self.command("git", "init", "--bare", "-b", "main", str(self.remote))
        self.command("git", "clone", str(self.remote), str(self.root))
        self.configure(self.root)
        (self.root / ".gitignore").write_text("work/\n.env.*\n.venv/\n")
        (self.root / "app.py").write_text("old code\n")
        (self.root / "requirements.txt").write_text("old-package==1\n")
        self.commit(self.root, "initial")
        self.command("git", "-C", str(self.root), "push", "origin", "main")
        self.command("git", "clone", str(self.remote), str(self.publisher))
        self.configure(self.publisher)
        self.service = phone.PhoneService(self.root)
        self.service.profile.write_text("PRIVATE_KEY=keep-me-private\n")
        self.old = self.service.git("rev-parse", "HEAD")
        self.output = io.StringIO()
        self.redirect = contextlib.redirect_stdout(self.output)
        self.redirect.__enter__()

    def tearDown(self):
        self.redirect.__exit__(None, None, None)
        self.tmp.cleanup()

    @staticmethod
    def command(*args):
        return subprocess.run(args, check=True, capture_output=True, text=True)

    def configure(self, root):
        self.command("git", "-C", str(root), "config", "user.name", "Test")
        self.command("git", "-C", str(root), "config", "user.email", "test@example.invalid")

    def commit(self, root, message):
        self.command("git", "-C", str(root), "add", ".")
        self.command("git", "-C", str(root), "commit", "-m", message)

    def advance(self, requirements=False, migration=False):
        (self.publisher / "app.py").write_text("new code\n")
        if requirements:
            (self.publisher / "requirements.txt").write_text("new-package==2\n")
        if migration:
            path = self.publisher / "supabase" / "migrations" / "test.sql"
            path.parent.mkdir(parents=True)
            path.write_text("SELECT 1;\n")
        self.commit(self.publisher, "new")
        self.command("git", "-C", str(self.publisher), "push", "origin", "main")
        return self.command("git", "-C", str(self.publisher), "rev-parse", "HEAD").stdout.strip()

    def test_dirty_repo_and_fetch_failure_preserve_running_app(self):
        self.advance()
        (self.root / "app.py").write_text("my uncommitted edits\n")
        with patch.object(self.service, "stop") as stop:
            with self.assertRaisesRegex(phone.ServiceError, "незакоммиченные"):
                self.service.update()
            stop.assert_not_called()
        self.assertEqual((self.root / "app.py").read_text(), "my uncommitted edits\n")
        (self.root / "app.py").write_text("old code\n")
        self.command(
            "git",
            "-C",
            str(self.root),
            "remote",
            "set-url",
            "origin",
            str(self.folder / "missing.git"),
        )
        with patch.object(self.service, "stop") as stop:
            with self.assertRaises(phone.ServiceError):
                self.service.update()
            stop.assert_not_called()
        self.assertEqual(self.service.git("rev-parse", "HEAD"), self.old)
        self.assertNotIn("keep-me-private", self.output.getvalue())

    def test_non_fast_forward_never_stops_or_discards_local_commits(self):
        self.advance()
        (self.root / "local.py").write_text("local commit")
        self.commit(self.root, "local")
        local = self.service.git("rev-parse", "HEAD")
        with patch.object(self.service, "stop") as stop:
            with self.assertRaises(phone.ServiceError):
                self.service.update()
            stop.assert_not_called()
        self.assertEqual(self.service.git("rev-parse", "HEAD"), local)
        self.assertTrue((self.root / "local.py").exists())

    def test_failed_new_start_restores_previous_code_and_environment(self):
        self.advance()
        with (
            patch.object(self.service, "supervisor_alive", return_value=True),
            patch.object(self.service, "stop") as stop,
            patch.object(
                self.service, "start", side_effect=[phone.ServiceError("new version failed"), None]
            ) as start,
        ):
            with self.assertRaisesRegex(phone.ServiceError, "Предыдущий код восстановлен"):
                self.service.update()
            stop.assert_called_once()
            self.assertEqual(start.call_count, 2)
        self.assertEqual(self.service.git("rev-parse", "HEAD"), self.old)
        self.assertEqual((self.root / "app.py").read_text(), "old code\n")
        self.assertEqual(self.service.profile.read_text(), "PRIVATE_KEY=keep-me-private\n")

    def test_dependency_failure_happens_before_stopping_and_uses_isolated_venv(self):
        self.advance(requirements=True)
        actual_run = self.service.run
        calls = []

        def run(args, label, env=None):
            calls.append(args)
            if "venv" in args:
                return
            if "pip" in args:
                raise phone.ServiceError("offline package index")
            return actual_run(args, label, env)

        with (
            patch.object(self.service, "run", side_effect=run),
            patch.object(self.service, "stop") as stop,
        ):
            with self.assertRaisesRegex(phone.ServiceError, "offline"):
                self.service.update()
            stop.assert_not_called()
        pip = next(command for command in calls if "pip" in command)
        self.assertTrue(pip[0].startswith(str(self.service.folder / "venvs")))
        self.assertEqual(self.service.git("rev-parse", "HEAD"), self.old)

    def test_migration_failure_blocks_old_code_without_rolling_back_database(self):
        target = self.advance(migration=True)
        actual_run = self.service.run

        def run(args, label, env=None):
            if "app.migrate" in args:
                raise phone.ServiceError("migration failed")
            return actual_run(args, label, env)

        with (
            patch.object(self.service, "run", side_effect=run),
            patch.object(self.service, "stop"),
            patch.object(self.service, "start") as start,
        ):
            with self.assertRaisesRegex(phone.ServiceError, "Автооткат БД"):
                self.service.update()
            start.assert_not_called()
        self.assertEqual(self.service.git("rev-parse", "HEAD"), target)
        self.assertTrue(self.service.read()["blocked"])
        with self.assertRaisesRegex(phone.ServiceError, "после миграций"):
            self.service.start()

    def test_blocked_update_can_retry_migration_and_preserves_guard_on_failure(self):
        private = {"blocked": True, "candidate_python": sys.executable}
        phone.private_json(self.service.state_path, private)
        actual_run = self.service.run

        def run(args, label, env=None):
            if "app.migrate" in args:
                raise phone.ServiceError("still unavailable")
            return actual_run(args, label, env)

        with (
            patch.object(self.service, "run", side_effect=run),
            patch.object(self.service, "start") as start,
        ):
            with self.assertRaisesRegex(phone.ServiceError, "still unavailable"):
                self.service.update()
            start.assert_not_called()
        self.assertTrue(self.service.read()["blocked"])

        def successful(args, label, env=None):
            if "app.migrate" in args:
                return
            return actual_run(args, label, env)

        with (
            patch.object(self.service, "run", side_effect=successful),
            patch.object(self.service, "start") as start,
        ):
            self.service.update()
            start.assert_called_once_with(python=sys.executable)
        self.assertFalse(self.service.read()["blocked"])

    def test_unchanged_dependencies_and_migrations_are_not_rerun(self):
        target = self.advance()
        actual_run = self.service.run
        calls = []

        def run(args, label, env=None):
            calls.append(args)
            return actual_run(args, label, env)

        with (
            patch.object(self.service, "run", side_effect=run),
            patch.object(self.service, "stop"),
            patch.object(self.service, "start") as start,
        ):
            self.service.update()
            start.assert_called_once()
        self.assertEqual(self.service.git("rev-parse", "HEAD"), target)
        self.assertFalse(any("pip" in command or "app.migrate" in command for command in calls))
        self.assertEqual(self.service.profile.read_text(), "PRIVATE_KEY=keep-me-private\n")


@unittest.skipIf(phone.fcntl is None, "phone_service requires fcntl (POSIX / Termux)")
class NativeTermuxWrapper(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.log = self.root / "calls.json"
        binary = self.root / "proot-distro"
        binary.write_text(
            "#!" + sys.executable + "\n"
            "import json, os, sys\n"
            "if sys.argv[1:] == ['login','--help']:\n"
            "    print(os.environ.get('PHONE_STUB_HELP','--detach --no-kill-on-exit'), file=sys.stderr if os.environ.get('PHONE_STUB_HELP_STDERR') else sys.stdout)\n"
            "else:\n"
            "    with open(os.environ['PHONE_STUB_LOG'],'w') as file: json.dump(sys.argv[1:],file)\n"
        )
        binary.chmod(0o700)
        self.script = Path(phone.__file__).with_name("knowly-phone")
        self.env = {
            **os.environ,
            "PATH": str(self.root) + os.pathsep + os.environ.get("PATH", ""),
            "PHONE_STUB_LOG": str(self.log),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def run_wrapper(self, *args):
        return subprocess.run(
            ["bash", str(self.script), *args], env=self.env, capture_output=True, text=True
        )

    def test_start_restart_update_keep_detached_proot_session_alive(self):
        for action, extra in (("start", ["--take-over"]), ("restart", []), ("update", [])):
            response = self.run_wrapper(action, *extra)
            self.assertEqual(response.returncode, 0, response.stderr)
            arguments = json.loads(self.log.read_text())
            self.assertIn("--detach", arguments)
            self.assertIn("--no-kill-on-exit", arguments)
            self.assertEqual(arguments[-len(extra) - 1 :], [action, *extra])
            self.assertEqual(arguments[:2], ["login", "ubuntu"])
            self.assertIn('"$@"', arguments[arguments.index("-c") + 1])
            self.assertIn("завершение ещё не подтверждено", response.stdout)

    def test_status_check_stop_run_foreground(self):
        for action in ("status", "check", "stop"):
            response = self.run_wrapper(action)
            self.assertEqual(response.returncode, 0, response.stderr)
            arguments = json.loads(self.log.read_text())
            self.assertNotIn("--detach", arguments)
            self.assertEqual(arguments[-1], action)
            self.assertIn("tools.phone_service", arguments)

    def test_help_on_stderr_is_detected(self):
        self.env["PHONE_STUB_HELP_STDERR"] = "1"
        response = self.run_wrapper("start", "--take-over")
        self.assertEqual(response.returncode, 0, response.stderr)
        self.assertIn("--detach", json.loads(self.log.read_text()))

    def test_unsupported_flags_and_shell_input_never_start_session(self):
        self.env["PHONE_STUB_HELP"] = "--detach"
        self.assertEqual(self.run_wrapper("start").returncode, 1)
        self.assertFalse(self.log.exists())
        self.assertEqual(self.run_wrapper("update; touch injected").returncode, 2)
        self.assertEqual(self.run_wrapper("start", "--take-over; touch injected").returncode, 2)
        self.assertFalse(self.log.exists())
