"""Small no-secrets subprocess runner; optional Linux bubblewrap boundary.

Resource limits alone are not a sandbox. Public servers should require bwrap or
run this entire worker in a separately isolated container.
"""

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from fastapi import HTTPException

_slots = asyncio.Semaphore(1)


def clean_env():
    path = os.defpath
    result = {"PATH": path, "PYTHONIOENCODING": "utf-8", "PYTHONNOUSERSITE": "1"}
    if sys.platform == "win32":
        systemroot = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or "C:\\Windows"
        result["SYSTEMROOT"] = systemroot
        result["WINDIR"] = systemroot
        result["PATH"] = f"{systemroot}\\System32;{systemroot};{path}"
    for name in ("TESSDATA_PREFIX", "CUDA_VISIBLE_DEVICES"):
        if os.getenv(name):
            result[name] = os.environ[name]
    return result


def command(entrypoint, args, directory):
    # Copy only code, not the repository's work/, keys or local database.
    root = Path(directory) / "code"
    package = root / "app"
    package.mkdir(parents=True)
    for source in Path(__file__).parent.glob("*.py"):
        shutil.copyfile(source, package / source.name)
    cmd = [
        sys.executable,
        "--knowly-child" if getattr(sys, "frozen", False) else "-I",
        str(package / entrypoint),
        *args,
    ]
    policy = os.getenv("KNOWLY_PARSER_SANDBOX", "limits")
    if policy not in ("limits", "required"):
        raise HTTPException(503, "Invalid parser sandbox policy")
    if policy == "required":
        binary = shutil.which("bwrap")
        if not binary or sys.platform != "linux":
            raise HTTPException(503, "A working Linux bubblewrap sandbox is required")
        mounts = []
        for path in dict.fromkeys(("/usr", "/lib", "/lib64", "/opt", sys.prefix, sys.base_prefix)):
            if Path(path).exists():
                mounts += ["--ro-bind", path, path]
        cmd = [
            binary,
            "--die-with-parent",
            "--unshare-all",
            "--new-session",
            *mounts,
            "--bind",
            directory,
            directory,
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",
            "--chdir",
            directory,
            *cmd,
        ]
    return cmd


async def run(entrypoint, args, data, timeout=20):
    async with _slots:
        with tempfile.TemporaryDirectory(prefix="knowly-parser-") as directory:
            root = Path(directory)
            stdin, stdout = root / "input", root / "output"
            stdin.write_bytes(data)
            with stdin.open("rb") as source, stdout.open("wb") as target:
                proc = subprocess.Popen(
                    command(entrypoint, args, directory),
                    stdin=source,
                    stdout=target,
                    stderr=subprocess.DEVNULL,
                    cwd=directory,
                    env=clean_env(),
                )
                deadline = time.monotonic() + timeout
                try:
                    while proc.poll() is None:
                        if time.monotonic() > deadline or stdout.stat().st_size > 4 * 1024 * 1024:
                            raise HTTPException(422, "Local processing limit exceeded")
                        await asyncio.sleep(0.03)
                    if proc.returncode:
                        raise HTTPException(
                            422, "Local processing failed; check installed tools and sandbox"
                        )
                finally:
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait()
            if stdout.stat().st_size > 4 * 1024 * 1024:
                raise HTTPException(422, "Local output too large")
            return stdout.read_bytes()


def child_limits(cpu=15):
    try:
        import resource
    except ImportError:
        return  # Windows still has parent-enforced time/output bounds; see platform limitations.
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    resource.setrlimit(resource.RLIMIT_AS, (1024**3, 1024**3))
    resource.setrlimit(resource.RLIMIT_FSIZE, (64 * 1024 * 1024, 64 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))
