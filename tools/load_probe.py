"""Synthetic API/worker load probe. Never uses a configured application database.

Run as a standalone process. Provider HTTP is replaced with a rejecting mock;
PostgreSQL mode creates and drops its own database on an explicit disposable host.
"""

import argparse
import asyncio
import hashlib
import json
import math
import os
import platform
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def distribution(values):
    ordered = sorted(values)
    return {
        "count": len(ordered),
        "p50_ms": round(ordered[math.ceil(len(ordered) * 0.5) - 1], 2) if ordered else None,
        "p95_ms": round(ordered[math.ceil(len(ordered) * 0.95) - 1], 2) if ordered else None,
        "max_ms": round(ordered[-1], 2) if ordered else None,
    }


def postgres_admin(value):
    """Refuse service URLs, keyword DSNs, DNS hosts and query-based host overrides."""
    try:
        parts = urlsplit(value)
        valid = (
            parts.scheme in ("postgres", "postgresql")
            and parts.hostname in ("127.0.0.1", "::1")
            and parts.path in ("/postgres", "/knowly_test")
            and not parts.query
            and not parts.fragment
            and 0 < (parts.port or 5432) < 65536
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("A disposable loopback PostgreSQL URL is required")
    return value


@contextmanager
def database(backend, folder):
    from app.db_pool import close_pools

    if backend == "sqlite":
        os.environ.update(KNOWLY_NODE_ROLE="device", KNOWLY_DB=str(folder / "db"))
        try:
            yield
        finally:
            close_pools()
        return

    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    admin = postgres_admin(os.environ["KNOWLY_LOAD_POSTGRES_ADMIN"])
    name = "knowly_load_" + uuid4().hex
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        os.environ.update(KNOWLY_NODE_ROLE="server", DATABASE_URL=make_conninfo(admin, dbname=name))
        # These Supabase stubs exist ONLY in the newly created disposable DB.
        with psycopg.connect(os.environ["DATABASE_URL"]) as c:
            c.execute("""
DO $$ BEGIN CREATE ROLE anon; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE ROLE authenticated; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
CREATE SCHEMA auth;
CREATE SCHEMA storage;
CREATE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql STABLE AS $$ SELECT nullif(current_setting('request.jwt.claim.sub',true),'')::uuid $$;
GRANT USAGE ON SCHEMA auth,storage TO authenticated;
CREATE TABLE storage.buckets(id text PRIMARY KEY,name text,public boolean,file_size_limit bigint,allowed_mime_types text[]);
CREATE TABLE storage.objects(id text PRIMARY KEY,bucket_id text,name text);
CREATE FUNCTION storage.foldername(name text) RETURNS text[] LANGUAGE sql AS $$ SELECT string_to_array(name,'/') $$;
ALTER TABLE storage.objects ENABLE ROW LEVEL SECURITY;
""")
            for file in sorted((ROOT / "supabase/migrations").glob("*.sql")):
                c.execute(file.read_text())
            # The freshly created disposable database now has all migration
            # contents, so record them for the same startup check as production.
            for file in sorted((ROOT / "supabase/migrations").glob("*.sql")):
                c.execute(
                    "INSERT INTO knowly_migrations VALUES(%s) ON CONFLICT(name) DO NOTHING",
                    (file.name,),
                )
        yield
    finally:
        close_pools()
        with psycopg.connect(admin, autocommit=True) as c:
            c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


async def scenario(config):
    import httpx
    from cryptography.fernet import Fernet

    from app import worker
    from app.blocking import snapshot
    from app.db import db
    from app.db_metrics import snapshot as database_snapshot
    from app.main import app
    from app.models import Task
    from app.security import encrypt
    from app.service import add_task, enqueue

    os.environ["KNOWLY_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
    accounts = [
        {"user": str(uuid4()), "source": str(uuid4()), "channel": str(10000 + i)}
        for i in range(config["accounts"])
    ]
    tokens = {"synthetic-" + a["user"]: a["user"] for a in accounts}
    jobs = {}
    with db(write=True) as c:
        for account in accounts:
            user, source, channel = (account[key] for key in ("user", "source", "channel"))
            c.execute(
                "INSERT INTO users VALUES(?,?)", (user, hashlib.sha256(user.encode()).hexdigest())
            )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)", (user, "cloud", "adult", "KZ")
            )
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (source, user, "telegram", json.dumps([channel])),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,1)", (source, user, json.dumps([channel]))
            )
            c.execute(
                "INSERT INTO source_secrets VALUES(?,?,?)",
                (
                    source,
                    user,
                    encrypt(json.dumps({"bot_token": "synthetic", "webhook_secret": "synthetic"})),
                ),
            )
            for number in range(6):
                add_task(
                    c,
                    user,
                    Task(
                        title=f"Synthetic task {number}",
                        duration_minutes=30,
                        deadline="2030-01-10T12:00:00Z",
                    ),
                )

    def seed_jobs():
        with db(write=True) as c:
            for index, account in enumerate(accounts):
                user, source, channel = (account[key] for key in ("user", "source", "channel"))
                # One backlogged account competes with smaller accounts in compute.
                for number in range(12 if index == 0 else 3):
                    ident = enqueue(c, user, "study", {}, "compute-" + str(number))
                    jobs[ident] = "compute"
                ident = enqueue(c, user, "renew", {}, "service")
                jobs[ident] = "service"
                ident = enqueue(
                    c,
                    user,
                    "reply",
                    {
                        "source_id": source,
                        "channel_id": channel,
                        "text": "slow" if index == 0 else "synthetic",
                    },
                    "reply",
                )
                jobs[ident] = "delivery"

    samples = {
        name: []
        for name in (
            "tasks",
            "callback",
            "health",
            "ready",
            "callback_ack",
            "callback_edit",
            "event_loop_lag",
        )
    }
    statuses = {name: {} for name in ("tasks", "callback", "health", "ready", "navigation")}
    queue_wait = {name: [] for name in ("compute", "service", "delivery")}
    receipt = {name: [] for name in queue_wait}
    execution = {name: [] for name in queue_wait}
    regular_delivery = {name: [] for name in ("wait_until_first_dispatch", "until_saved_receipt")}
    dispatch_started = {}
    first_seen, completed, compute_order = set(), set(), []
    overlap = {
        "tasks_during_compute": 0,
        "callback_during_compute": 0,
        "callback_during_slow_send": 0,
    }
    invalid_task_payloads = 0
    active_compute = 0
    slow_send_active = False
    compute_started = asyncio.Event()
    lock = threading.Lock()
    wire = {"auth": 0, "ack": 0, "edit": 0, "send": 0, "unexpected": 0}
    real_dispatch, real_complete = worker.dispatch, worker.complete
    started = None
    warmup_started = time.perf_counter()
    warmup_seconds = None
    enqueue_batch_ms = None

    async def dispatch(job):
        nonlocal active_compute
        group = jobs[job["id"]]
        dispatch_started[job["id"]] = time.perf_counter()
        with lock:
            if job["id"] not in first_seen:
                first_seen.add(job["id"])
                queue_wait[group].append((time.perf_counter() - started) * 1000)
                if group == "delivery" and job["user_id"] != accounts[0]["user"]:
                    regular_delivery["wait_until_first_dispatch"].append(
                        (time.perf_counter() - started) * 1000
                    )
                if group == "compute":
                    compute_order.append(job["user_id"])
        if group in ("compute", "service"):
            if group == "compute":
                active_compute += 1
                compute_started.set()
            try:
                await asyncio.sleep(config["compute_ms"] / 1000 if group == "compute" else 0.005)
                return {"status": "synthetic"}
            finally:
                if group == "compute":
                    active_compute -= 1
        return await real_dispatch(job)

    def complete(job, result):
        saved = real_complete(job, result)
        if saved:
            with lock:
                completed.add(job["id"])
                receipt[jobs[job["id"]]].append((time.perf_counter() - started) * 1000)
                if jobs[job["id"]] == "delivery" and job["user_id"] != accounts[0]["user"]:
                    regular_delivery["until_saved_receipt"].append(
                        (time.perf_counter() - started) * 1000
                    )
                execution[jobs[job["id"]]].append(
                    (time.perf_counter() - dispatch_started[job["id"]]) * 1000
                )
        return saved

    async def provider(request):
        nonlocal slow_send_active
        began = time.perf_counter()
        path = request.url.path.rsplit("/", 1)[-1]
        if request.url.host == "knowly-load.invalid" and request.url.path == "/auth/v1/user":
            wire["auth"] += 1
            await asyncio.sleep(config["provider_ms"] / 1000)
            user = tokens.get(request.headers.get("authorization", "").removeprefix("Bearer "))
            return httpx.Response(200 if user else 401, json={"id": user})
        if request.url.host == "api.telegram.org" and path in (
            "answerCallbackQuery",
            "editMessageText",
            "sendMessage",
        ):
            name = {"answerCallbackQuery": "ack", "editMessageText": "edit", "sendMessage": "send"}[
                path
            ]
            wire[name] += 1
            body = json.loads(request.content)
            is_slow = body.get("text") == "slow"
            if is_slow:
                slow_send_active = True
            try:
                await asyncio.sleep(
                    (config["slow_provider_ms"] if is_slow else config["provider_ms"]) / 1000
                )
            finally:
                if is_slow:
                    slow_send_active = False
            if name in ("ack", "edit"):
                samples["callback_" + name].append((time.perf_counter() - began) * 1000)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})
        wire["unexpected"] += 1
        raise AssertionError("Unexpected provider operation blocked")

    real_client = httpx.AsyncClient

    def client_factory(**kwargs):
        # Also covers modules which imported http_client before this probe.
        kwargs.setdefault("transport", httpx.MockTransport(provider))
        return real_client(**kwargs)

    def count(name, value):
        key = str(value)
        statuses[name][key] = statuses[name].get(key, 0) + 1

    async def request(client, name, method, url, **kwargs):
        began = time.perf_counter()
        if name in ("tasks", "callback") and active_compute:
            overlap[name + "_during_compute"] += 1
        if name == "callback" and slow_send_active:
            overlap["callback_during_slow_send"] += 1
        response = await client.request(method, url, **kwargs)
        samples[name].append((time.perf_counter() - began) * 1000)
        count(name, response.status_code)
        return response

    async def visitor(account):
        nonlocal invalid_task_payloads
        async with real_client(
            transport=httpx.ASGITransport(app=app),
            base_url="http://in-process",
            headers={"Authorization": "Bearer synthetic-" + account["user"]},
        ) as client:
            for number in range(config["rounds"]):
                tasks = await request(client, "tasks", "GET", "/api/tasks")
                if tasks.status_code == 200:
                    rows = tasks.json()
                    if (
                        not isinstance(rows, list)
                        or len(rows) != 6
                        or any(row.get("user_id") != account["user"] for row in rows)
                    ):
                        invalid_task_payloads += 1
                response = await request(
                    client,
                    "callback",
                    "POST",
                    "/hooks/telegram/" + account["source"],
                    headers={"x-telegram-bot-api-secret-token": "synthetic"},
                    json={
                        "callback_query": {
                            "id": str(uuid4()),
                            "from": {"id": int(account["channel"]), "is_bot": False},
                            "message": {
                                "message_id": 1,
                                "chat": {"id": int(account["channel"]), "type": "private"},
                            },
                            "data": "k:" + ("tasks" if number % 2 == 0 else "menu"),
                        }
                    },
                )
                if response.status_code == 200:
                    count("navigation", response.json()["results"][0]["status"])
                await request(client, "health", "GET", "/health")
                await request(client, "ready", "GET", "/ready")

    async def lag():
        while True:
            target = time.perf_counter() + 0.02
            await asyncio.sleep(0.02)
            # Bound report memory independently of the duration watchdog.
            if len(samples["event_loop_lag"]) < 6000:
                samples["event_loop_lag"].append(max(0, time.perf_counter() - target) * 1000)

    async def deny_real_http(*args, **kwargs):
        wire["unexpected"] += 1
        raise AssertionError("Real provider HTTP is disabled in the synthetic probe")

    worker_task = lag_task = None
    with (
        patch("httpx.AsyncClient", side_effect=client_factory),
        patch("httpx.AsyncHTTPTransport.handle_async_request", deny_real_http),
        patch.object(worker, "dispatch", dispatch),
        patch.object(worker, "complete", complete),
    ):
        try:
            worker_task = asyncio.create_task(worker.loop())
            # Wait for the REAL worker reporter; do not fabricate readiness.
            from app.readiness import check

            async def measured():
                nonlocal started, lag_task, warmup_seconds, enqueue_batch_ms
                while (await asyncio.to_thread(check))["status"] != "ready":
                    if worker_task.done():
                        await worker_task
                        raise RuntimeError("Worker exited before readiness")
                    await asyncio.sleep(0.02)
                warmup_seconds = time.perf_counter() - warmup_started
                started = time.perf_counter()
                await asyncio.to_thread(seed_jobs)
                enqueue_batch_ms = (time.perf_counter() - started) * 1000
                lag_task = asyncio.create_task(lag())
                await compute_started.wait()
                await asyncio.gather(*(visitor(account) for account in accounts))
                while len(completed) < len(jobs):
                    if worker_task.done():
                        await worker_task
                        raise RuntimeError("Worker exited before receipts")
                    await asyncio.sleep(0.02)

            await asyncio.wait_for(measured(), 60)
            capacity = snapshot()
        finally:
            for task in (worker_task, lag_task):
                if task is not None:
                    task.cancel()
            await asyncio.gather(
                *(task for task in (worker_task, lag_task) if task is not None),
                return_exceptions=True,
            )

    with db(read_only=True) as c:
        final = {
            row["status"]: row["n"]
            for row in c.execute("SELECT status,count(*) AS n FROM jobs GROUP BY status").fetchall()
        }
    first_grants = [
        compute_order.index(a["user"]) + 1 for a in accounts if a["user"] in compute_order
    ]
    target = config["accounts"] * config["rounds"]
    checks = {
        "all_http_successful": all(
            statuses[name] == {"200": target} for name in ("tasks", "callback", "health", "ready")
        ),
        "all_screens_updated": statuses["navigation"] == {"updated": target},
        "all_jobs_completed": final == {"completed": len(jobs)},
        "expected_provider_calls": wire
        == {
            "auth": target,
            "ack": target,
            "edit": target,
            "send": config["accounts"],
            "unexpected": 0,
        },
        "all_accounts_received_compute": len(first_grants) == config["accounts"],
        "task_payloads_correct": invalid_task_payloads == 0,
        "callback_p95_within_budget": distribution(samples["callback"])["p95_ms"]
        <= config["callback_budget_ms"],
    }
    return {
        "schema_version": 1,
        "scope": "synthetic_single_process_asgi_api_and_worker",
        "external_services": "mocked_no_network",
        "probe_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "configuration": config,
        "runtime": {
            "python": platform.python_version(),
            "architecture": platform.machine(),
            "logical_cpus": os.cpu_count(),
        },
        "warmup_seconds": round(warmup_seconds, 3),
        "enqueue_batch_ms": round(enqueue_batch_ms, 2),
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "latency": {key: distribution(values) for key, values in samples.items()},
        "http_and_navigation_statuses": statuses,
        "overlap": overlap,
        "queue": {
            "time_origin": "bulk_enqueue_start_including_admission_and_commit",
            "expected_jobs": len(jobs),
            "final_statuses": final,
            "wait_until_first_dispatch": {
                key: distribution(values) for key, values in queue_wait.items()
            },
            "until_saved_receipt": {key: distribution(values) for key, values in receipt.items()},
            "dispatch_until_saved_receipt": {
                key: distribution(values) for key, values in execution.items()
            },
            "first_compute_grant_positions_sorted": sorted(first_grants),
            "delivery_other_accounts": {
                key: distribution(values) for key, values in regular_delivery.items()
            },
        },
        "provider_calls": wire,
        "blocking_capacity_at_end": capacity,
        "database_timings": database_snapshot(),
        "checks": checks,
        "passed": all(checks.values()),
        "limitations": [
            "No TCP/TLS, real provider or phone measurements",
            "API and worker share one process and DB pool",
            "Queue starts with a finite bulk backlog; this is not sustained arrival capacity",
            "Latency includes failed HTTP responses; status counts must be read with percentiles",
            "Ready may use its normal one-second cache",
            "No cold-start or multi-worker capacity claim",
        ],
    }


def arguments():
    def bounded(low, high):
        def parse(value):
            try:
                number = int(value)
                if low <= number <= high:
                    return number
            except ValueError:
                pass
            raise argparse.ArgumentTypeError(f"Expected an integer in {low}..{high}")

        return parse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("sqlite", "postgres"), default="sqlite")
    parser.add_argument("--disposable-postgres", action="store_true")
    parser.add_argument(
        "--idle-probe",
        action="store_true",
        help="Measure idle SQL and jobs from a separate producer process",
    )
    parser.add_argument("--accounts", type=bounded(2, 16), default=6)
    parser.add_argument("--rounds", type=bounded(1, 8), default=4)
    parser.add_argument("--delivery-concurrency", type=bounded(1, 4), default=2)
    parser.add_argument("--provider-ms", type=bounded(0, 500), default=20)
    parser.add_argument("--slow-provider-ms", type=bounded(0, 2000), default=400)
    parser.add_argument("--compute-ms", type=bounded(0, 500), default=100)
    parser.add_argument("--callback-budget-ms", type=bounded(1, 60000), default=1000)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.backend == "postgres":
        if not args.disposable_postgres or os.getenv("KNOWLY_TEST_DISPOSABLE") != "1":
            parser.error("PostgreSQL requires --disposable-postgres and KNOWLY_TEST_DISPOSABLE=1")
        try:
            postgres_admin(os.getenv("KNOWLY_LOAD_POSTGRES_ADMIN", ""))
        except ValueError:
            parser.error(
                "KNOWLY_LOAD_POSTGRES_ADMIN must identify a disposable loopback PostgreSQL"
            )
    return args


def main():
    args = arguments()
    if not args.child:
        # Child cannot inherit real .env settings, tokens, DB URLs or model keys.
        env = {"PATH": os.defpath, "PYTHONUNBUFFERED": "1", "KNOWLY_TEST_DISPOSABLE": "1"}
        if os.name == "nt":
            for key in ("SYSTEMROOT", "WINDIR", "PATH"):
                if os.getenv(key):
                    env[key] = os.environ[key]
        if args.backend == "postgres":
            env["KNOWLY_LOAD_POSTGRES_ADMIN"] = os.environ["KNOWLY_LOAD_POSTGRES_ADMIN"]
        try:
            result = subprocess.run(
                [sys.executable, "-m", "tools.load_probe", *sys.argv[1:], "--child"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=90,
            )
            report = json.loads(result.stdout)
        except (subprocess.TimeoutExpired, ValueError):
            print(
                "Synthetic probe failed; no provider credentials or exception details printed.",
                file=sys.stderr,
            )
            return 1
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            # Exclusive creation prevents clobbering a report or following a symlink.
            with args.output.open("x", encoding="utf-8") as file:
                os.chmod(args.output, 0o600)
                json.dump(report, file, ensure_ascii=False, indent=2)
                file.write("\n")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return result.returncode

    config = {
        key: value
        for key, value in vars(args).items()
        if key not in ("child", "output", "disposable_postgres")
    }
    os.environ.update(
        KNOWLY_MODE="cloud",
        KNOWLY_AUTH_MODE="supabase",
        SUPABASE_URL="https://knowly-load.invalid",
        SUPABASE_PUBLISHABLE_KEY="synthetic",
        KNOWLY_REQUIRE_WORKER="1",
        KNOWLY_TELEGRAM_TYPING="0",
        KNOWLY_PROACTIVE="0",
        KNOWLY_WEB_WATCHER_POLL="0",
        KNOWLY_DEPLOYMENT_ID="load-probe",
        KNOWLY_DELIVERY_CONCURRENCY=str(args.delivery_concurrency),
    )
    try:
        with tempfile.TemporaryDirectory(prefix="knowly-load-") as folder:
            with database(args.backend, Path(folder)):
                if args.idle_probe:
                    from tools.idle_probe import scenario as idle_scenario

                    report = asyncio.run(idle_scenario(config))
                else:
                    report = asyncio.run(scenario(config))
    except Exception as error:
        print(
            json.dumps({"schema_version": 1, "passed": False, "error_type": type(error).__name__})
        )
        return 1
    print(json.dumps(report))
    return 0 if report["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
