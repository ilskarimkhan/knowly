"""Gate C end-to-end verification: DB migrations, Mini App chat/BYOB controls & full user loop.

Runs completely offline under KNOWLY_OFFLINE=1 without external network calls.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.chat_access_control import process_incoming_chat_message
from app.db import db, revision
from app.main import app
from app.migrate import apply_migrations, list_migration_files, validate_migration_files
from app.miniapp_shell import render
from app.privacy import erase_account, request_erasure
from app.security import encrypt

NODE = shutil.which("node")


def _signed_init_data(bot_token: str, uid: int = 777) -> str:
    values = {
        "auth_date": str(int(time.time())),
        "user": json.dumps({"id": uid}, separators=(",", ":")),
    }
    data = "\n".join(f"{k}={v}" for k, v in sorted(values.items()))
    key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    values["hash"] = hmac.new(key, data.encode(), hashlib.sha256).hexdigest()
    return urlencode(values)


class _MockPostgresRow(dict):
    pass


class _MockPostgresCursor:
    def __init__(self, rows):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _MockPostgresConn:
    postgres = True

    def __init__(self):
        self.installed: set[str] = set()
        self.executed_scripts: list[str] = []

    def execute(self, sql, args=()):
        low = sql.strip().lower()
        if "information_schema.tables" in low:
            return _MockPostgresCursor([{"ok": 1}] if self.installed else [])
        if "from knowly_migrations" in low:
            if args:
                return _MockPostgresCursor([{"name": args[0]}] if args[0] in self.installed else [])
            return _MockPostgresCursor([{"name": n} for n in sorted(self.installed)])
        if low.startswith("insert into knowly_migrations"):
            self.installed.add(str(args[0]))
            return _MockPostgresCursor([])
        return _MockPostgresCursor([])

    def executescript(self, script: str):
        self.executed_scripts.append(script)


class TestGateCEndToEndFlow(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = os.path.join(self.tmp.name, "gate_c.db")
        self.user = str(uuid4())
        self.token = f"gate-c-tok-{self.user}"
        self.bot_token = "123456:ABCdefGhIJKlmNoPQRsTUVwxyZ1234567890"
        self.channel_id = "777"
        self.source_id = str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.db_path,
                "KNOWLY_FILE_ROOT": os.path.join(self.tmp.name, "files"),
                "KNOWLY_STORAGE": "local",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "hybrid",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_OFFLINE": "1",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=False,
        )
        self.env.start()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.token.encode()).hexdigest()),
            )
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (self.source_id, self.user, "telegram", json.dumps([self.channel_id])),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,1)",
                (self.source_id, self.user, json.dumps([self.channel_id])),
            )
            c.execute(
                "INSERT INTO source_secrets VALUES(?,?,?)",
                (
                    self.source_id,
                    self.user,
                    encrypt(
                        json.dumps(
                            {
                                "bot_token": self.bot_token,
                                "webhook_secret": "a" * 32,
                            }
                        )
                    ),
                ),
            )

    def tearDown(self):
        self.env.stop()
        try:
            self.tmp.cleanup()
        except Exception:
            pass

    def _bearer(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    async def test_migrations_inventory_idempotency_and_erasure_alignment(self):
        validation = validate_migration_files()
        self.assertTrue(validation["ok"], msg=f"Migration parity failed: {validation}")
        self.assertEqual(validation["missing_in_migrations"], [])
        self.assertEqual(validation["missing_in_erasure"], [])
        self.assertEqual(validation["rls_warnings"], [])
        files = [f.name for f in list_migration_files()]
        self.assertIn("20261030142237_knowly_study_pack_versions.sql", files)
        self.assertIn("20261207000000_chat_permissions_and_drafts.sql", files)
        self.assertIn("20261207010000_brain_artifacts_and_memory.sql", files)

        mock_pg = _MockPostgresConn()
        pending_before = apply_migrations(mock_pg, dry_run=True)
        self.assertEqual(len(pending_before), len(files))

        applied_first = apply_migrations(mock_pg, dry_run=False)
        self.assertEqual(applied_first, files)
        applied_second = apply_migrations(mock_pg, dry_run=False)
        self.assertEqual(applied_second, [])
        self.assertEqual(apply_migrations(mock_pg, dry_run=True), [])

        # Verify erasure wipes newly registered Gate C / memory / artifact / study_version tables
        now = time.time()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO user_memory_facts VALUES(?,?,?,?,?,?)",
                (str(uuid4()), self.user, "goal", "pass exam", "profile", now),
            )
            art_id = str(uuid4())
            c.execute(
                "INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,?,?)",
                (art_id, self.user, "pdf", "Summary", "topic", 1, "v1", now, now),
            )
            c.execute(
                "INSERT INTO artifact_versions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                ("v1", art_id, self.user, 1, "", "", "{}", "{}", "", "", "{}", now),
            )
            request_erasure(c, self.user)
        res = await erase_account(self.user)
        self.assertEqual(res["status"], "completed")

        with closing(sqlite3.connect(self.db_path)) as raw:
            for tbl in ("user_memory_facts", "artifacts", "artifact_versions", "chat_permissions"):
                self.assertEqual(
                    raw.execute(
                        f"SELECT COUNT(*) FROM {tbl} WHERE user_id=?", (self.user,)
                    ).fetchone()[0],
                    0,
                )

    async def test_miniapp_chat_permissions_drafts_and_byob_onboarding_api(self):
        client = TestClient(app)
        init_data = _signed_init_data(self.bot_token, uid=777)
        base = f"/mini/{self.source_id}"

        with patch.dict(
            os.environ,
            {
                "KNOWLY_OFFLINE": "0",
                "KNOWLY_PUBLIC_BASE_URL": "https://knowly.example",
            },
        ):
            # Tampered init_data must fail closed
            bad_res = client.post(f"{base}/chats", json={"init_data": init_data + "&tampered=1"})
            self.assertIn(bad_res.status_code, (401, 403))

            # Initial BYOB onboarding status (step 1 & 3 done, step 4 schedule missing)
            ob0 = client.post(f"{base}/onboarding/byob", json={"init_data": init_data})
            self.assertEqual(ob0.status_code, 200, ob0.text)
            ob0_data = ob0.json()
            self.assertTrue(ob0_data["credentials_configured"])
            self.assertTrue(ob0_data["private_chat_linked"])
            self.assertFalse(ob0_data["schedule_configured"])
            self.assertFalse(ob0_data["ready_for_first_plan"])
            self.assertNotIn(self.bot_token, json.dumps(ob0_data))

            # Save new BYOB credentials via Mini App + verify webhook (mocked live Telegram API)
            new_tok = "987654:XYZdefGhIJKlmNoPQRsTUVwxyZ1234567890"
            saved = client.post(
                f"{base}/onboarding/byob/credentials",
                json={"init_data": init_data, "bot_token": new_tok},
            )
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertTrue(saved.json()["credentials_configured"])
            self.assertNotIn(new_tok, json.dumps(saved.json()))

            # Re-sign initData with the newly stored bot_token!
            init_data2 = _signed_init_data(new_tok, uid=777)
            expected_url = f"https://knowly.example/hooks/telegram/{self.source_id}"

            async def _fake_tg(method, url, **kwargs):
                if url.endswith("/getMe"):
                    return {"ok": True, "result": {"username": "knowly_pilot_bot"}}
                if url.endswith("/getWebhookInfo"):
                    return {
                        "ok": True,
                        "result": {"url": expected_url, "pending_update_count": 0},
                    }
                raise AssertionError(f"Unexpected Telegram URL: {url}")

            with patch("app.connectors.request_json", side_effect=_fake_tg):
                verified = client.post(
                    f"{base}/onboarding/byob/verify", json={"init_data": init_data2}
                )
            self.assertEqual(verified.status_code, 200, verified.text)
            self.assertTrue(verified.json()["ok"])
            self.assertTrue(verified.json()["webhook_matches"])
            self.assertEqual(verified.json()["bot_username"], "knowly_pilot_bot")

            lk = client.post(f"{base}/onboarding/byob/link-code", json={"init_data": init_data2})
            self.assertEqual(lk.status_code, 200, lk.text)
            self.assertTrue(lk.json()["command"].startswith("/start "))

            # Switch chat permission via Mini App API & test Draft & Approve moderation
            for mode in ("read_only", "draft_approve"):
                upd = client.post(
                    f"{base}/chats/permission",
                    json={
                        "init_data": init_data2,
                        "chat_id": "-1008800",
                        "chat_mode": mode,
                        "chat_title": "БИВТ-2026 Физика",
                    },
                )
                self.assertEqual(upd.status_code, 200, upd.text)
                self.assertEqual(upd.json()["chat"]["chat_mode"], mode)

            chats_list = client.post(f"{base}/chats", json={"init_data": init_data2})
            self.assertEqual(chats_list.status_code, 200)
            self.assertEqual(chats_list.json()["chats"][0]["chat_mode"], "draft_approve")

            # Seed context and trigger 2 pending drafts
            now_dt = datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)
            process_incoming_chat_message(
                user_id=self.user,
                chat_id="-1008800",
                text="Пара по физике завтра в 11:00, аудитория 505.",
                sender_name="Староста",
                external_message_id="m1",
                reference_datetime=now_dt,
            )
            d1 = process_incoming_chat_message(
                user_id=self.user,
                chat_id="-1008800",
                text="Где завтра пара по физике?",
                sender_name="Иван",
                external_message_id="m2",
                reference_datetime=now_dt,
            )
            d2 = process_incoming_chat_message(
                user_id=self.user,
                chat_id="-1008800",
                text="Какая аудитория для пары по физике?",
                sender_name="Анна",
                external_message_id="m3",
                reference_datetime=now_dt,
            )
            self.assertEqual(d1.status, "draft_created")
            self.assertEqual(d2.status, "draft_created")

            pending = client.post(
                f"{base}/chats/drafts", json={"init_data": init_data2, "status": "pending"}
            )
            self.assertEqual(pending.status_code, 200)
            self.assertEqual(len(pending.json()["drafts"]), 2)

            app_res = client.post(
                f"{base}/chats/draft/approve",
                json={
                    "init_data": init_data2,
                    "draft_id": d1.reply_draft["id"],
                    "edited_text": "Физика завтра в 11:00, аудитория 505!",
                },
            )
            self.assertEqual(app_res.status_code, 200, app_res.text)
            self.assertEqual(app_res.json()["draft"]["status"], "sent")
            self.assertEqual(
                app_res.json()["draft"]["draft_text"], "Физика завтра в 11:00, аудитория 505!"
            )

            rej_res = client.post(
                f"{base}/chats/draft/reject",
                json={"init_data": init_data2, "draft_id": d2.reply_draft["id"]},
            )
            self.assertEqual(rej_res.status_code, 200)
            self.assertEqual(rej_res.json()["draft"]["status"], "rejected")

        # Also check REST onboarding endpoints under KNOWLY_OFFLINE=1 (honest diagnostic)
        rest_ob = client.get(f"/api/sources/{self.source_id}/onboarding", headers=self._bearer())
        self.assertEqual(rest_ob.status_code, 200)
        rest_wh = client.post(
            f"/api/sources/{self.source_id}/verify-webhook", headers=self._bearer()
        )
        self.assertEqual(rest_wh.status_code, 200)
        self.assertTrue(rest_wh.json()["offline_mode"])
        self.assertTrue(rest_wh.json()["token_format_valid"])
        self.assertIn("Офлайн/локальный режим", rest_wh.json()["diagnostic"])

    async def test_miniapp_shell_csp_js_syntax_and_dom_controls(self):
        html_doc = render("testnonce")
        self.assertIn("script-src 'nonce-testnonce'", html_doc)
        self.assertIn('data-view="chats"', html_doc)
        self.assertIn('data-view="onboarding"', html_doc)
        self.assertIn("showChatPermissions", html_doc)
        self.assertIn("showByobOnboarding", html_doc)
        self.assertNotIn("innerHTML", html_doc)

        m = re.search(r'<script nonce="testnonce">\n(.*?)\n</script>', html_doc, re.S)
        self.assertIsNotNone(m)
        script_body = m.group(1)

        if NODE:
            # 1. Verify full script JS syntax via `node --check` (stdin as module/script file in temp)
            js_file = Path(self.tmp.name) / "miniapp_check.js"
            js_file.write_text(script_body, encoding="utf-8")
            syntax = subprocess.run([NODE, "--check", str(js_file)], capture_output=True, text=True)
            self.assertEqual(syntax.returncode, 0, msg=syntax.stderr)

            # 2. Simulate DOM execution of showChatPermissions and showByobOnboarding
            p_idx = script_body.index("async function showChatPermissions(ticket)")
            o_idx = script_body.index("async function showByobOnboarding(ticket)")
            s_idx = script_body.index("async function show(ticket=++navVersion)")
            chats_fn = script_body[p_idx:o_idx].strip()
            onb_fn = script_body[o_idx:s_idx].strip()

            harness = r"""
const assert = require('node:assert/strict');
class Node {
  constructor(tag){this.tag=tag;this.children=[];this.textContent='';this.value='';this.placeholder='';this.type='';this.rows=0;}
  append(...nodes){this.children.push(...nodes);}
  prepend(...nodes){this.children.unshift(...nodes);}
}
const document={createElement:tag=>new Node(tag)};
const element=(tag,text,cls)=>{const n=new Node(tag);n.textContent=text||'';n.className=cls||'';return n};
const button=(text,fn,cls)=>{const b=element('button',text,cls);b.onclick=fn;return b};
function all(root){return [root,...root.children.flatMap(all)]}

(async()=>{
  const content=new Node('main'),status={textContent:''},calls=[];
  const base=title=>{const c=element('section');c.append(element('h2',title));content.append(c);return c};
  const action=async fn=>await fn(),show=async()=>{};
  const call=async(path,body={})=>{
    calls.push({path,body});
    if(path==='/chats')return {chats:[{id:'p1',chat_id:'-1001',chat_title:'Math Group',chat_mode:'off',platform:'telegram',max_replies_per_hour:3}],badges:{off:'🚫 Off',read_only:'👁 Read-Only',draft_approve:'📝 Draft & Approve',auto_reply:'🤖 Auto-Reply'}};
    if(path==='/chats/drafts')return {drafts:[{id:'d1',chat_id:'-1001',chat_title:'Math Group',trigger_sender:'Alex',trigger_text:'When is homework due?',draft_text:'Due Friday at 18:00.'}]};
    if(path==='/onboarding/byob')return {ready_for_first_plan:false,steps:[{id:'botfather_token',title:'1. Токен бота (@BotFather)',status:'action_required',detail:'Need token',diagnostics:['Open @BotFather']}]};
    if(path==='/onboarding/byob/verify')return {ok:false,diagnostic:'Офлайн режим: токен валиден'};
    if(path==='/onboarding/byob/link-code')return {command:'/start testcode',expires_in_seconds:600};
    return {};
  };

  const showChats=new Function('document','content','status','navVersion','call','element','base','button','action','show','return '+process.env.CHATS_FN)(document,content,status,1,call,element,base,button,action,show);
  await showChats(1);
  let nodes=all(content);
  assert(nodes.some(n=>n.textContent.includes('Math Group')));
  await nodes.find(n=>n.tag==='button'&&n.textContent.includes('Read-Only')).onclick();
  assert(calls.some(c=>c.path==='/chats/permission'&&c.body.chat_mode==='read_only'));
  await nodes.find(n=>n.tag==='button'&&n.textContent.includes('Отправить')).onclick();
  assert(calls.some(c=>c.path==='/chats/draft/approve'&&c.body.draft_id==='d1'));

  content.children=[];
  const showOnb=new Function('document','content','status','navVersion','call','element','base','button','action','show','return '+process.env.ONB_FN)(document,content,status,1,call,element,base,button,action,show);
  await showOnb(1);
  nodes=all(content);
  assert(nodes.some(n=>n.textContent.includes('Guided BYOB-онбординг')));
  await nodes.find(n=>n.tag==='button'&&n.textContent==='Проверить токен и webhook').onclick();
  await nodes.find(n=>n.tag==='button'&&n.textContent==='Создать код привязки').onclick();
  assert(calls.some(c=>c.path==='/onboarding/byob/verify'));
  assert(calls.some(c=>c.path==='/onboarding/byob/link-code'));
})().catch(e=>{console.error(e);process.exit(1)});
"""
            res = subprocess.run(
                [NODE, "-e", harness],
                env={**os.environ, "CHATS_FN": chats_fn, "ONB_FN": onb_fn},
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr)

    async def test_end_to_end_core_loop_chat_to_plan_and_study_session(self):
        client = TestClient(app)
        init_data = _signed_init_data(self.bot_token, uid=777)

        # Step 1: Configure timezone & daily study windows for all 7 weekdays
        windows = [{"weekday": d, "start": "09:00", "end": "22:00"} for d in range(7)]
        tt = client.put(
            "/api/timetable",
            headers=self._bearer(),
            json={
                "timezone": "Asia/Almaty",
                "available_windows": windows,
                "blocked_windows": [],
                "exceptions": [],
            },
        )
        self.assertEqual(tt.status_code, 200, tt.text)

        # Onboarding should now report ready_for_first_plan=True
        ob = client.get(f"/api/sources/{self.source_id}/onboarding", headers=self._bearer())
        self.assertEqual(ob.status_code, 200)
        self.assertTrue(ob.json()["ready_for_first_plan"])

        # Step 2: Enable a study group chat in `read_only`
        perm = client.put(
            "/api/chats/-1007001/permission",
            headers=self._bearer(),
            json={
                "chat_mode": "read_only",
                "chat_title": "Алгоритмы и СД",
                "owner_chat_id": self.channel_id,
            },
        )
        self.assertEqual(perm.status_code, 200, perm.text)

        # Step 3: Incoming group assignment extracts task candidate with Gate A provenance
        ref_dt = datetime.now(timezone.utc)
        ingest = process_incoming_chat_message(
            user_id=self.user,
            chat_id="-1007001",
            chat_title="Алгоритмы и СД",
            text="Сдать лабораторную работу №4 по графам завтра в 18:00",
            sender_name="Преподаватель",
            external_message_id="alg-lab-4",
            reference_datetime=ref_dt,
            tz_name="Asia/Almaty",
        )
        self.assertEqual(ingest.status, "processed_read_only")
        self.assertEqual(len(ingest.extracted_proposals), 1)
        proposal_id = ingest.extracted_proposals[0]["id"]

        # Step 4: Confirm proposal via REST `/api/chat/proposals/{id}/apply`
        applied = client.post(
            f"/api/chat/proposals/{proposal_id}/apply",
            headers=self._bearer(),
            json={"timezone_name": "Asia/Almaty"},
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        task_id = applied.json()["task_id"]

        # Step 5: Verify task is persisted and scheduled into today's & horizon deterministic plan
        tasks = client.get("/api/tasks", headers=self._bearer())
        self.assertEqual(tasks.status_code, 200)
        self.assertTrue(any(t["id"] == task_id for t in tasks.json()))

        plan_today = client.get("/api/plan/today", headers=self._bearer())
        self.assertEqual(plan_today.status_code, 200, plan_today.text)
        plan_horizon = client.get("/api/plan/horizon?days=7", headers=self._bearer())
        self.assertEqual(plan_horizon.status_code, 200, plan_horizon.text)
        scheduled_task_ids = {
            step["task_id"]
            for day in plan_horizon.json().get("days", [])
            for step in day.get("steps", [])
        }
        self.assertIn(task_id, scheduled_task_ids)

        # Step 6: Record a Study Station session against the confirmed task & check versioned packs endpoint
        with db(write=True) as c:
            cur_rev = revision(c, self.user)
        with patch.dict(os.environ, {"KNOWLY_OFFLINE": "0"}):
            rec = client.post(
                f"/mini/{self.source_id}/study/record",
                json={
                    "init_data": init_data,
                    "task_id": task_id,
                    "minutes": 25,
                    "expected_revision": cur_rev,
                    "request_id": str(uuid4()),
                },
            )
        self.assertEqual(rec.status_code, 201, rec.text)
        rec_data = rec.json()
        self.assertEqual(rec_data["minutes"], 25)
        self.assertEqual(rec_data["status"], "recorded")
        self.assertEqual(rec_data["progress"]["remaining_minutes"], 20)

        with patch.dict(os.environ, {"KNOWLY_OFFLINE": "0"}):
            hist = client.post(
                f"/mini/{self.source_id}/study/history",
                json={"init_data": init_data, "task_id": task_id, "page": 0},
            )
        self.assertEqual(hist.status_code, 200, hist.text)
        self.assertEqual(len(hist.json().get("sessions", [])), 1)
        self.assertEqual(hist.json()["sessions"][0]["minutes"], 25)

        # Archived study-pack versions endpoint enforces server-only invariant per STUDY_VERSIONS.md
        dev_versions = client.get(
            f"/api/study-station/{task_id}/versions",
            headers=self._bearer(),
        )
        self.assertEqual(dev_versions.status_code, 409)
        self.assertEqual(dev_versions.json()["detail"]["code"], "STUDY_HISTORY_SERVER_ONLY")

        with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}):
            srv_versions = client.get(
                f"/api/study-station/{task_id}/versions",
                headers=self._bearer(),
            )
            self.assertEqual(srv_versions.status_code, 200, srv_versions.text)
            self.assertEqual(srv_versions.json()["items"], [])


if __name__ == "__main__":
    unittest.main()
