"""Read-only Telegram Mini App authenticated per request with signed initData."""

import hashlib
import hmac
import json
import re
import secrets
import time
from urllib.parse import parse_qsl
from uuid import UUID

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import Field

from app.blocking import run
from app.db import db
from app.models import Model
from app.privacy import active
from app.security import decrypt

router = APIRouter(tags=["telegram-miniapp"])


class RequestData(Model):
    init_data: str = Field(min_length=1, max_length=8192)


def verify(data, token, now=None):
    try:
        pairs = parse_qsl(data, keep_blank_values=True, strict_parsing=True, max_num_fields=40)
        fields = dict(pairs)
        if len(fields) != len(pairs) or not re.fullmatch(r"[0-9a-f]{64}", fields.get("hash", "")):
            raise ValueError()
        signature = fields.pop("hash")
        stamp = int(fields["auth_date"])
        now = time.time() if now is None else now
        if not 0 <= now - stamp <= 3600:
            raise ValueError()
        check = "\n".join(k + "=" + v for k, v in sorted(fields.items()))
        key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        expected = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            raise ValueError()
        person = json.loads(fields["user"])
        if not isinstance(person, dict) or type(person.get("id")) is not int or person["id"] <= 0:
            raise ValueError()
        return str(person["id"])
    except (KeyError, ValueError, TypeError, json.JSONDecodeError):
        raise HTTPException(401, "Invalid or expired Telegram authentication") from None


def snapshot(source_id, data):
    from app.runtime import deployment_mode
    from app.telegram_navigation import access
    from app.telegram_reads import TASKS

    if deployment_mode() == "local":
        raise HTTPException(403, "Network access disabled")
    with db(read_only=True) as c:
        row = c.execute(
            "SELECT s.user_id,k.ciphertext FROM sources s JOIN source_secrets k ON k.source_id=s.id AND k.user_id=s.user_id WHERE s.id=? AND s.platform='telegram'",
            (source_id,),
        ).fetchone()
        if not row:
            raise HTTPException(401, "Invalid Telegram authentication")
        try:
            token = json.loads(decrypt(row["ciphertext"]))["bot_token"]
            channel = verify(data, token)
        except (KeyError, ValueError, TypeError):
            raise HTTPException(401, "Invalid Telegram authentication") from None
        user = row["user_id"]
        active(c, user)
        if not access(c, user, source_id, channel):
            raise HTTPException(403, "Telegram chat is not linked")
        tasks = [dict(item) for item in c.execute(TASKS, (user, 0)).fetchall()[:5]]
        cards = [
            dict(item)
            for item in c.execute(
                "SELECT id,prompt,due_at FROM learning_cards WHERE user_id=? AND archived=0 AND due_at<=? ORDER BY due_at,id LIMIT 5",
                (user, time.time()),
            ).fetchall()
        ]
        events = [
            dict(item)
            for item in c.execute(
                "SELECT e.title,e.start_at,s.timezone FROM calendar_events e JOIN calendar_sources s ON s.id=e.source_id AND s.user_id=e.user_id WHERE e.user_id=? AND s.enabled=1 AND e.end_at>? ORDER BY e.start_at,e.id LIMIT 5",
                (user, time.time()),
            ).fetchall()
        ]
        active(c, user)
        if not access(c, user, source_id, channel):
            raise HTTPException(403, "Telegram chat is not linked")
        return {"tasks": tasks, "cards": cards, "events": events}


@router.post("/mini/{source_id}/data")
async def data(source_id: UUID, body: RequestData):
    return JSONResponse(
        await run(snapshot, str(source_id), body.init_data),
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/mini/{source_id}")
async def page(source_id: UUID):
    nonce = secrets.token_urlsafe(20)
    html = """<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'nonce-NONCE' https://telegram.org; style-src 'nonce-NONCE'; connect-src 'self'; base-uri 'none'; form-action 'none'"><script src="https://telegram.org/js/telegram-web-app.js"></script><title>Knowly</title><style nonce="NONCE">*{box-sizing:border-box}body{margin:0;font:16px system-ui;color:var(--tg-theme-text-color,#19243b);background:var(--tg-theme-bg-color,#f6f7fb)}header{padding:24px 20px 8px}h1{margin:0;font-size:27px}small{opacity:.7}nav{display:flex;gap:8px;padding:16px 20px;overflow:auto}button{border:0;border-radius:16px;padding:12px 16px;font:inherit;background:var(--tg-theme-secondary-bg-color,#e8ecf6);color:inherit}button[aria-selected=true]{background:var(--tg-theme-button-color,#4f63cd);color:var(--tg-theme-button-text-color,#fff)}main{padding:0 20px 30px}.card{padding:16px;margin:10px 0;border-radius:18px;background:var(--tg-theme-secondary-bg-color,#fff);overflow-wrap:anywhere}.meta{font-size:13px;opacity:.7;margin-top:6px}#status{padding:10px 20px} </style></head><body><header><h1>Knowly</h1><small>Учёба в одном месте</small></header><nav><button data-view="tasks" aria-selected="true">Задачи</button><button data-view="cards" aria-selected="false">Повторение</button><button data-view="events" aria-selected="false">Календарь</button></nav><div id="status" role="status">Загружаем…</div><main id="content"></main><script nonce="NONCE">const tg=window.Telegram?.WebApp;const content=document.querySelector('#content'),status=document.querySelector('#status');let state=null,view='tasks';function show(){content.replaceChildren();document.querySelectorAll('nav button').forEach(b=>b.setAttribute('aria-selected',String(b.dataset.view===view)));const items=state[view];if(!items.length){status.textContent='Здесь пока пусто.';return}status.textContent='Показаны ближайшие пять записей';for(const item of items){const card=document.createElement('div'),label=document.createElement('div'),meta=document.createElement('div');card.className='card';meta.className='meta';label.textContent=item.title||item.prompt||'';meta.textContent=view==='tasks'?`${item.minutes} мин · срок ${new Date(item.deadline).toLocaleString('ru-RU')}`:view==='events'?new Date(item.start_at*1000).toLocaleString('ru-RU',{timeZone:item.timezone}):'Пора повторить';card.append(label,meta);content.append(card)}}document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{view=b.dataset.view;if(state)show()});if(!tg?.initData){status.textContent='Откройте приложение из личного чата с ботом.'}else{tg.ready();tg.expand();fetch(location.pathname+'/data',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({init_data:tg.initData}),cache:'no-store'}).then(r=>{if(!r.ok)throw Error();return r.json()}).then(value=>{state=value;show()}).catch(()=>{status.textContent='Не удалось открыть данные. Проверьте привязку бота и попробуйте снова.'})}</script></body></html>""".replace(
        "NONCE", nonce
    )
    return HTMLResponse(
        html,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )
