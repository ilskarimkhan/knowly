"""Knowly local backend. Tokens are provisioned out of band; no public signup."""
import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator

SCHEMA = '''
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,platform TEXT NOT NULL,channels TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,source_id TEXT NOT NULL,event_id TEXT NOT NULL,text TEXT NOT NULL,UNIQUE(source_id,event_id));
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,message_id TEXT,title TEXT NOT NULL,minutes INTEGER NOT NULL,deadline TEXT NOT NULL,UNIQUE(user_id,message_id));
CREATE TABLE IF NOT EXISTS schedules(user_id TEXT PRIMARY KEY,timezone TEXT NOT NULL,slots TEXT NOT NULL);
'''

@contextmanager
def db():
    connection = sqlite3.connect(os.getenv('KNOWLY_DB', 'work/knowly.db'), timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        connection.executescript(SCHEMA)
        yield connection
        connection.commit()
    finally:
        connection.close()

async def owner(authorization: str = Header(default='')):
    if not authorization.startswith('Bearer '):
        raise HTTPException(401, 'Bearer token required')
    digest = hashlib.sha256(authorization[7:].encode()).hexdigest()
    with db() as c:
        row = c.execute('SELECT id FROM users WHERE token_hash=?', (digest,)).fetchone()
    if not row:
        raise HTTPException(401, 'Invalid token')
    return row['id']

class Source(BaseModel):
    platform: Literal['telegram', 'ms_teams', 'whatsapp']
    allowed_channels: list[str] = Field(min_length=1, max_length=100)

class Message(BaseModel):
    event_id: str = Field(min_length=1, max_length=200)
    channel_id: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=20000)

class Task(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    duration_minutes: int = Field(ge=5, le=480)
    deadline: datetime
    message_id: str | None = None

    @field_validator('deadline')
    @classmethod
    def aware(cls, value):
        if value.tzinfo is None:
            raise ValueError('deadline must include timezone')
        return value.astimezone(timezone.utc)

class Slot(BaseModel):
    weekday: int = Field(ge=0, le=6, description='Monday=0')
    start: time
    end: time

    @field_validator('end')
    @classmethod
    def ordered(cls, value, info):
        start = info.data.get('start')
        if value.tzinfo or (start and start.tzinfo):
            raise ValueError('slots must use local wall time')
        if start and value <= start:
            raise ValueError('end must follow start; split overnight slots')
        return value

class Schedule(BaseModel):
    timezone: str = 'Asia/Qyzylorda'
    available_windows: list[Slot] = Field(max_length=100)

    @field_validator('timezone')
    @classmethod
    def valid_zone(cls, value):
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError:
            raise ValueError('unknown IANA timezone')
        return value

app = FastAPI(title='Knowly Backend', version='0.1.0', description='Local foundation; integrations and AI are not connected.')
app.add_middleware(CORSMiddleware, allow_origins=[x for x in os.getenv('KNOWLY_CORS_ORIGINS','http://localhost:3000').split(',') if x], allow_methods=['GET','POST','PUT'], allow_headers=['Authorization','Content-Type'])

@app.get('/health')
async def health():
    return {'status':'ok'}

@app.post('/api/sources', status_code=201)
async def create_source(body: Source, user=Depends(owner)):
    ident = str(uuid4())
    with db() as c:
        c.execute('INSERT INTO sources VALUES(?,?,?,?)',(ident,user,body.platform,json.dumps(sorted(set(body.allowed_channels)))))
    return {'id':ident, 'status':'configured', **body.model_dump()}

@app.post('/api/sources/{source_id}/messages')
async def ingest(source_id: str, body: Message, user=Depends(owner)):
    with db() as c:
        source = c.execute('SELECT * FROM sources WHERE id=? AND user_id=?',(source_id,user)).fetchone()
        if not source:
            raise HTTPException(404,'Source not found')
        if body.channel_id not in json.loads(source['channels']):
            return {'status':'discarded'}
        # Best-effort redaction only. Do not claim complete PII anonymization.
        clean = re.sub(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', '[EMAIL]', body.text)
        clean = re.sub(r'(?<!\w)\+?\d[\d ()-]{7,}\d(?!\w)', '[NUMBER]', clean)
        ident = str(uuid4())
        c.execute('INSERT OR IGNORE INTO messages VALUES(?,?,?,?,?)',(ident,user,source_id,body.event_id,clean))
        saved = c.execute('SELECT id FROM messages WHERE source_id=? AND event_id=?',(source_id,body.event_id)).fetchone()['id']
    return {'id':saved,'status':'accepted' if saved == ident else 'duplicate'}

@app.post('/api/tasks', status_code=201)
async def create_task(body: Task, user=Depends(owner)):
    ident = str(uuid4())
    with db() as c:
        if body.message_id and not c.execute('SELECT 1 FROM messages WHERE id=? AND user_id=?',(body.message_id,user)).fetchone():
            raise HTTPException(404,'Message not found')
        try:
            c.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?)',(ident,user,body.message_id,body.title,body.duration_minutes,body.deadline.isoformat()))
        except sqlite3.IntegrityError:
            raise HTTPException(409,'Task already exists for this message')
    return {'id':ident,**body.model_dump()}

@app.put('/api/timetable')
async def timetable(body: Schedule, user=Depends(owner)):
    for weekday in range(7):
        slots = sorted((s for s in body.available_windows if s.weekday==weekday), key=lambda s:s.start)
        if any(a.end>b.start for a,b in zip(slots,slots[1:])):
            raise HTTPException(422,'Available windows overlap')
    with db() as c:
        c.execute('INSERT OR REPLACE INTO schedules VALUES(?,?,?)',(user,body.timezone,json.dumps([s.model_dump(mode='json') for s in body.available_windows])))
    return body

@app.get('/api/plan/today')
async def plan(plan_date: date | None = None, user=Depends(owner)):
    with db() as c:
        schedule = c.execute('SELECT * FROM schedules WHERE user_id=?',(user,)).fetchone()
        tasks = c.execute('SELECT * FROM tasks WHERE user_id=? ORDER BY deadline,id',(user,)).fetchall()
    if not schedule:
        raise HTTPException(409,'Configure timetable first')
    zone = ZoneInfo(schedule['timezone'])
    now = datetime.now(timezone.utc)
    day = plan_date or now.astimezone(zone).date()
    windows = []
    for raw in json.loads(schedule['slots']):
        slot = Slot(**raw)
        if slot.weekday == day.weekday():
            start = datetime.combine(day,slot.start,zone).astimezone(timezone.utc)
            end = datetime.combine(day,slot.end,zone).astimezone(timezone.utc)
            start = max(start,now)
            if start<end:
                windows.append([start,end])
    windows.sort()
    steps, unscheduled = [], []
    for task in tasks:
        deadline = datetime.fromisoformat(task['deadline'])
        duration = timedelta(minutes=task['minutes'])
        placed = False
        if len(steps)<4:
            for window in windows:
                end = window[0]+duration
                if end<=window[1] and end<=deadline:
                    steps.append({'task_id':task['id'],'title':task['title'],'start':window[0].isoformat(),'end':end.isoformat(),'step_order':len(steps)+1})
                    window[0] = end
                    placed = True
                    break
        if not placed:
            unscheduled.append({'task_id':task['id'],'reason':'deadline_passed' if deadline<=now else 'no_capacity_before_deadline_or_step_limit'})
    return {'plan_date':day,'timezone':schedule['timezone'],'steps':steps,'unscheduled':unscheduled,'persisted':False}
