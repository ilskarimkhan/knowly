"""Probe an already built pilot image, using only disposable synthetic data."""

import argparse
import subprocess
import time
from uuid import uuid4


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", default="knowly-backend:pilot")
    args = parser.parse_args()
    name = "knowly-probe-" + uuid4().hex[:12]
    docker = ["docker", "--host=unix:///var/run/docker.sock"]

    def command(*argv):
        return subprocess.run(
            docker + list(argv), check=True, capture_output=True, text=True
        ).stdout

    try:
        command(
            "run",
            "--detach",
            "--name",
            name,
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--pids-limit",
            "128",
            "--memory",
            "768m",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=256m,mode=1777",
            "--env",
            "KNOWLY_MODE=local",
            "--env",
            "KNOWLY_NODE_ROLE=device",
            "--env",
            "KNOWLY_AUTH_MODE=local",
            "--env",
            "KNOWLY_DB=/tmp/probe.db",
            "--env",
            "KNOWLY_FILE_ROOT=/tmp/files",
            args.image,
        )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            result = subprocess.run(
                docker
                + [
                    "exec",
                    name,
                    "python",
                    "-c",
                    "import http.client; c=http.client.HTTPConnection('127.0.0.1',8000,timeout=2); c.request('GET','/health'); assert c.getresponse().status==200",
                ],
                capture_output=True,
            )
            if result.returncode == 0:
                break
            time.sleep(0.2)
        else:
            raise RuntimeError("Container startup timed out")
        setup = """
import hashlib,json
from pathlib import Path
from app.db import db
user='11111111-1111-4111-8111-111111111111'
with db(write=True) as c:
    c.execute('INSERT INTO users VALUES(?,?)',(user,hashlib.sha256(b'probe-only').hexdigest()))
assert not Path('/opt/knowly/.env.supabase').exists()
assert not Path('/opt/knowly/deploy/.env').exists()
assert not Path('/opt/knowly/work').exists()
assert __import__('os').getuid()==10001
import httpx
with httpx.Client(base_url='http://127.0.0.1:8000',trust_env=False,headers={'Authorization':'Bearer probe-only'}) as client:
    r=client.post('/api/documents',files={'file':('probe.txt',b'Newton force equals mass acceleration')})
    assert r.status_code==201,r.text
    document=r.json()['id']
    assert client.get('/api/documents/'+document+'/download').content.startswith(b'Newton')
    assert 'requestFullscreen' in client.get('/api/documents/'+document+'/viewer').text
    assert client.put('/api/timetable',json={'available_windows':[{'weekday':0,'start':'16:00','end':'18:00'}]}).status_code==200
    task=client.post('/api/tasks',json={'title':'Physics','duration_minutes':30,'deadline':'2030-01-10T12:00:00Z'}).json()['id']
    plan=client.get('/api/plan/today?plan_date=2030-01-07').json()
    assert len(plan['steps'])==1
    assert client.post('/api/plan/save',json={'plan_date':'2030-01-07','expected_version':0,'expected_revision':plan['revision']}).status_code==200
    assert client.patch('/api/tasks/'+task+'/status',json={'status':'completed'}).status_code==200
    assert client.get('/api/plan/saved/2030-01-07').json()['stale']
"""
        command("exec", name, "python", "-c", setup)
        command("exec", name, "python", "-m", "app.worker", "--once")
        result = command(
            "exec",
            name,
            "python",
            "-c",
            """
import json,httpx
with httpx.Client(base_url='http://127.0.0.1:8000',trust_env=False,headers={'Authorization':'Bearer probe-only'}) as client:
    plan=client.get('/api/plan/saved/2030-01-07').json()
    assert not plan['stale'],plan
    assert plan['steps']==[],plan
    assert plan['version']==2,plan
print(json.dumps({'status':'passed','api':True,'parser_subprocess':True,'read_only_non_root':True,'no_secret_files_in_image':True,'worker_replanned':True}))
""",
        )
        print(result.strip())
    finally:
        subprocess.run(docker + ["rm", "--force", name], capture_output=True)


if __name__ == "__main__":
    main()
