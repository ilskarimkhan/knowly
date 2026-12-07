"""Transactional SQLite development store / Supabase PostgreSQL store.

Postgres schema is installed explicitly with `python -m app.migrate`.
Never use the service connection string in a browser.
"""

import hashlib
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from app import db_metrics
from app.auth_hub_schema import SCHEMA as AUTH_HUB_SCHEMA
from app.brain_schema import SCHEMA as BRAIN_SCHEMA
from app.calendar_schema import SCHEMA as CALENDAR_SCHEMA
from app.chat_permissions_schema import SCHEMA as CHAT_PERMISSIONS_SCHEMA
from app.continuation_schema import SCHEMA as CONTINUATION_SCHEMA
from app.db_errors import unavailable
from app.learning_schema import REMINDER_SCHEMA
from app.learning_schema import SCHEMA as LEARNING_SCHEMA
from app.offline_schema import SCHEMA
from app.operations_schema import SCHEMA as OPERATIONS_SCHEMA
from app.provenance_schema import SCHEMA as PROVENANCE_SCHEMA
from app.review_schema import SCHEMA as REVIEW_SCHEMA
from app.source_evidence_schema import SCHEMA as SOURCE_EVIDENCE_SCHEMA
from app.study_sessions_schema import SCHEMA as STUDY_SESSIONS_SCHEMA
from app.study_versions_schema import SCHEMA as STUDY_VERSIONS_SCHEMA
from app.task_actions_schema import SCHEMA as TASK_ACTIONS_SCHEMA
from app.telegram_business_schema import SCHEMA as TELEGRAM_BUSINESS_SCHEMA
from app.voice_settings_schema import SCHEMA as VOICE_SETTINGS_SCHEMA
from app.web_watcher_schema import SCHEMA as WEB_WATCHER_SCHEMA

_sqlite_ready = set()
_sqlite_lock = threading.Lock()

BASE = """
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,platform TEXT NOT NULL,channels TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,source_id TEXT NOT NULL,event_id TEXT NOT NULL,text TEXT NOT NULL,UNIQUE(source_id,event_id));
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,message_id TEXT,title TEXT NOT NULL,minutes INTEGER NOT NULL,deadline TEXT NOT NULL,UNIQUE(user_id,message_id));
CREATE TABLE IF NOT EXISTS schedules(user_id TEXT PRIMARY KEY,timezone TEXT NOT NULL,slots TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS user_state(user_id TEXT PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS task_details(task_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,status TEXT NOT NULL,subject TEXT NOT NULL,exam_weight DOUBLE PRECISION NOT NULL DEFAULT 0,confidence DOUBLE PRECISION NOT NULL DEFAULT 1,not_before TEXT);
CREATE TABLE IF NOT EXISTS schedule_details(user_id TEXT PRIMARY KEY,blocked TEXT NOT NULL,exceptions TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS message_details(message_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,channel_id TEXT NOT NULL,external_id TEXT NOT NULL,occurred_at TEXT NOT NULL,mode TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,kind TEXT NOT NULL,payload TEXT NOT NULL,status TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,available_at DOUBLE PRECISION NOT NULL,lease_until DOUBLE PRECISION,lease_token TEXT,result TEXT,error TEXT,dedupe_key TEXT NOT NULL,UNIQUE(user_id,dedupe_key));
CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,plan_date TEXT NOT NULL,version INTEGER NOT NULL,base_revision INTEGER NOT NULL,content TEXT NOT NULL,UNIQUE(user_id,plan_date));
CREATE TABLE IF NOT EXISTS changes(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,revision INTEGER NOT NULL,kind TEXT NOT NULL,created_at TEXT NOT NULL,entity_id TEXT);
CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,name TEXT NOT NULL,kind TEXT NOT NULL,preview TEXT NOT NULL,text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chunks(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,document_id TEXT NOT NULL,ordinal INTEGER NOT NULL,text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS resources(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,task_id TEXT NOT NULL,content TEXT NOT NULL,UNIQUE(user_id,task_id));
CREATE TABLE IF NOT EXISTS attempts(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,resource_id TEXT NOT NULL,question_id TEXT NOT NULL,request_id TEXT NOT NULL,correct INTEGER NOT NULL,created_at TEXT NOT NULL,UNIQUE(user_id,request_id));
CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,request_id TEXT NOT NULL,response TEXT NOT NULL,UNIQUE(user_id,request_id));
CREATE TABLE IF NOT EXISTS proposals(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,base_revision INTEGER NOT NULL,actions TEXT NOT NULL,status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS source_secrets(source_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,ciphertext TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS source_options(source_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,agent_channels TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS link_codes(code_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL,platform TEXT NOT NULL,expires DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS usage_daily(user_id TEXT NOT NULL,usage_date TEXT NOT NULL,calls INTEGER NOT NULL,PRIMARY KEY(user_id,usage_date));
CREATE TABLE IF NOT EXISTS bot_routes(source_id TEXT NOT NULL,user_id TEXT NOT NULL,channel_id TEXT NOT NULL,service_url TEXT NOT NULL,PRIMARY KEY(source_id,channel_id));
CREATE TABLE IF NOT EXISTS subscriptions(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,source_id TEXT NOT NULL,expires_at DOUBLE PRECISION NOT NULL);
CREATE INDEX IF NOT EXISTS jobs_ready ON jobs(status,available_at);
CREATE INDEX IF NOT EXISTS tasks_owner ON tasks(user_id,deadline);
CREATE INDEX IF NOT EXISTS changes_owner ON changes(user_id,revision);
CREATE INDEX IF NOT EXISTS chunks_owner ON chunks(user_id,document_id);
CREATE INDEX IF NOT EXISTS attempts_review_lookup ON attempts(user_id,resource_id,question_id,created_at DESC,id DESC);
"""


class Connection:
    def __init__(self, raw, postgres=False, read_only=False):
        self.raw, self.postgres, self.read_only = raw, postgres, read_only

    def execute(self, sql, args=()):
        if self.read_only and not sql.lstrip().upper().startswith("SELECT "):
            raise ValueError("Read connection accepts SELECT statements only")
        started, failed = time.monotonic(), True
        try:
            result = self.raw.execute(sql.replace("?", "%s") if self.postgres else sql, args)
            failed = False
            return result
        finally:
            db_metrics.record("sql_execute", started, failed)

    def executescript(self, script):
        if self.read_only:
            raise ValueError("Scripts require a transactional connection")
        started, failed = time.monotonic(), True
        try:
            if self.postgres:
                self.raw.execute(script)
            else:
                self.raw.executescript(script)
            failed = False
        finally:
            db_metrics.record("sql_script", started, failed)


@contextmanager
def db(write=False, read_only=False, initialize=True):
    # Explicit SELECT-only paths avoid a remote BEGIN/COMMIT for each small read.
    # Existing callers keep their original transaction/rollback semantics.
    if not initialize and (write or not read_only):
        raise ValueError("An uninitialized database probe must be read-only")
    if write and read_only:
        raise ValueError("A write transaction cannot be read-only")
    from app.runtime import deployment_mode, node_role

    url = os.getenv("DATABASE_URL") if node_role() == "server" else None
    if not url and node_role() == "server" and os.getenv("KNOWLY_AUTH_MODE") == "supabase":
        raise RuntimeError(
            "Supabase server requires DATABASE_URL; refusing a local database fallback"
        )
    if url:
        if deployment_mode() == "local" or os.getenv("KNOWLY_OFFLINE") == "1":
            raise RuntimeError("Offline mode cannot use a remote database; use the device role")
        from app.db_pool import pool_for

        pool = pool_for(url)
        started, failed = time.monotonic(), True
        try:
            raw = pool.getconn()
            failed = False
        except Exception as error:
            converted = unavailable(error)
            if converted is not None:
                raise converted from None
            raise
        finally:
            db_metrics.record("pool_wait", started, failed)
        try:
            if read_only:
                raw.autocommit = True
        except BaseException:
            pool.putconn(raw)
            raise
        c = Connection(raw, True, read_only)
    else:
        path = os.getenv("KNOWLY_DB", "work/knowly.db")
        if initialize:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        driver = sqlite3
        cipher = os.getenv("KNOWLY_SQLITE_CIPHER", "sqlite")
        if cipher not in ("sqlite", "sqlcipher"):
            raise RuntimeError("Invalid KNOWLY_SQLITE_CIPHER")
        if cipher == "sqlcipher":
            try:
                import sqlcipher3 as driver
            except ImportError:
                raise RuntimeError("Install a supported SQLCipher Python driver first") from None
            if not os.getenv("KNOWLY_ENCRYPTION_KEY"):
                raise RuntimeError("SQLCipher requires the profile encryption key")
        from app.db_policy import sqlite_busy_seconds

        target = path if initialize else Path(path).resolve().as_uri() + "?mode=ro"
        raw = driver.connect(target, timeout=sqlite_busy_seconds(), uri=not initialize)
        try:
            if cipher == "sqlcipher":
                key = hashlib.sha256(
                    ("knowly-sqlite-v1:" + os.environ["KNOWLY_ENCRYPTION_KEY"]).encode()
                ).hexdigest()
                raw.execute("PRAGMA key=\"x'" + key + "'\"")
                if not raw.execute("PRAGMA cipher_version").fetchone():
                    raw.close()
                    raise RuntimeError("SQLCipher support is missing; refusing plaintext fallback")
                raw.execute("PRAGMA cipher_memory_security=ON")
            if initialize and path != ":memory:":
                Path(path).chmod(0o600)
            raw.row_factory = driver.Row
            raw.execute("PRAGMA foreign_keys=ON")
            # Schema setup once per file/key, not dozens of DDL checks per query.
            if initialize:
                with _sqlite_lock:
                    info = Path(path).stat() if path != ":memory:" else None
                    identity = (
                        (
                            str(Path(path).resolve()),
                            info.st_dev,
                            info.st_ino,
                            cipher,
                            hashlib.sha256(
                                os.getenv("KNOWLY_ENCRYPTION_KEY", "").encode()
                            ).digest(),
                        )
                        if info
                        else None
                    )
                    ready = (
                        identity in _sqlite_ready
                        and raw.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone()
                    )
                    if not ready:
                        raw.execute("PRAGMA journal_mode=WAL")
                        raw.executescript(
                            BASE
                            + SCHEMA
                            + REVIEW_SCHEMA
                            + PROVENANCE_SCHEMA
                            + CONTINUATION_SCHEMA
                            + SOURCE_EVIDENCE_SCHEMA
                            + TASK_ACTIONS_SCHEMA
                            + STUDY_SESSIONS_SCHEMA
                            + STUDY_VERSIONS_SCHEMA
                            + OPERATIONS_SCHEMA
                            + CALENDAR_SCHEMA
                            + LEARNING_SCHEMA
                            + REMINDER_SCHEMA
                            + TELEGRAM_BUSINESS_SCHEMA
                            + VOICE_SETTINGS_SCHEMA
                            + AUTH_HUB_SCHEMA
                            + WEB_WATCHER_SCHEMA
                            + BRAIN_SCHEMA
                            + CHAT_PERMISSIONS_SCHEMA
                        )
                        if identity:
                            if len(_sqlite_ready) >= 128:
                                _sqlite_ready.clear()
                            _sqlite_ready.add(identity)
            if write:
                started, failed = time.monotonic(), True
                try:
                    raw.execute("BEGIN IMMEDIATE")
                    failed = False
                finally:
                    db_metrics.record("sqlite_write_wait", started, failed)
        except BaseException as error:
            raw.close()
            converted = unavailable(error)
            if converted is not None:
                raise converted from None
            raise
        c = Connection(raw, read_only=read_only)
    started, failed = time.monotonic(), True
    try:
        yield c
        raw.commit()
        failed = False
    except BaseException as error:
        raw.rollback()
        converted = unavailable(error)
        if converted is not None:
            raise converted from None
        raise
    finally:
        db_metrics.record("db_transaction", started, failed)
        if url:
            pool.putconn(raw)
        else:
            raw.close()


def revision(c, user):
    from app.privacy import active

    active(c, user)
    c.execute(
        "INSERT INTO user_state(user_id,revision) VALUES(?,0) ON CONFLICT(user_id) DO NOTHING",
        (user,),
    )
    # Serialize writes per user in PostgreSQL. SQLite uses BEGIN IMMEDIATE.
    row = c.execute(
        "SELECT revision FROM user_state WHERE user_id=?" + (" FOR UPDATE" if c.postgres else ""),
        (user,),
    ).fetchone()
    if c.postgres:
        active(c, user)  # Revocation may have committed while this transaction waited.
    return row["revision"]


def changed(c, user, kind, entity_id=None):
    from datetime import datetime, timezone
    from uuid import uuid4

    value = revision(c, user) + 1
    c.execute("UPDATE user_state SET revision=? WHERE user_id=?", (value, user))
    c.execute(
        "INSERT INTO changes VALUES(?,?,?,?,?,?)",
        (str(uuid4()), user, value, kind, datetime.now(timezone.utc).isoformat(), entity_id),
    )
    from app.sync import capture

    capture(c, user, kind, entity_id, value)
    return value
