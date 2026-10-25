"""Verify the internal parser boundary on a built image, with synthetic bytes."""

import argparse
import subprocess
import time
from uuid import uuid4


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", default="knowly-backend:pilot")
    args = parser.parse_args()
    suffix = uuid4().hex[:10]
    name, network = "knowly-parser-probe-" + suffix, "knowly-parser-net-" + suffix
    docker = ["docker", "--host=unix:///var/run/docker.sock"]

    def command(*arguments, **kwargs):
        return subprocess.run(
            docker + list(arguments), check=True, capture_output=True, text=True, **kwargs
        ).stdout

    try:
        command("network", "create", "--internal", network)
        command(
            "run",
            "--detach",
            "--name",
            name,
            "--network",
            network,
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=32",
            "--memory=768m",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=128m,mode=1777",
            "--env",
            "KNOWLY_PARSER_TOKEN=probe-only",
            "--env",
            "KNOWLY_MODE=local",
            args.image,
            "uvicorn",
            "app.parser_service:app",
            "--host",
            "0.0.0.0",
            "--port",
            "8001",
            "--no-access-log",
        )
        for _ in range(30):
            try:
                command(
                    "exec",
                    name,
                    "python",
                    "-c",
                    "import http.client; c=http.client.HTTPConnection('127.0.0.1',8001,timeout=1); c.request('GET','/health'); assert c.getresponse().status==200",
                )
                break
            except subprocess.CalledProcessError:
                time.sleep(0.2)
        else:
            raise RuntimeError("Parser did not become healthy")
        code = r"""
import os,socket
assert os.getuid()==10001
assert not any(os.getenv(k) for k in ('DATABASE_URL','GROQ_API_KEY','GEMINI_API_KEY','KNOWLY_ENCRYPTION_KEY','SUPABASE_SECRET_KEY','SUPABASE_SERVICE_ROLE_KEY'))
try:
    socket.create_connection(('1.1.1.1',443),timeout=1)
except OSError:
    pass
else:
    raise AssertionError('Unexpected Internet route')
print('Parser has no application secrets and no Internet route.')
"""
        print(command("exec", "--interactive", name, "python", "-", input=code).strip())
        client = r"""
import httpx
with httpx.Client(base_url='http://TARGET:8001',trust_env=False,timeout=20) as c:
    assert c.post('/parse/txt',content=b'study').status_code==401
    r=c.post('/parse/txt',content='Алгебра: задания 1–5.'.encode(),headers={'X-Knowly-Parser-Token':'probe-only'})
    assert r.status_code==200,r.text
    assert 'Алгебра' in r.json()['text']
print('Authenticated RPC and real bounded parser subprocess: OK')
""".replace("TARGET", name)
        print(
            command(
                "run",
                "--rm",
                "--interactive",
                "--network",
                network,
                args.image,
                "python",
                "-",
                input=client,
            ).strip()
        )
    finally:
        subprocess.run(docker + ["rm", "--force", name], capture_output=True)
        subprocess.run(docker + ["network", "rm", network], capture_output=True)


if __name__ == "__main__":
    main()
