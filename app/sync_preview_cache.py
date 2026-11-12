"""Private, consent-gated local cache of public-only synced study previews.

This is a disposable projection, not a StudyPack or an offline grading source.
It never writes resources, outbox, or authorization state. Previously downloaded
bytes cannot be revoked remotely while a device is offline.
"""

import json
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import Field, StrictBool, StrictInt, ValidationError, field_validator, model_validator

from app.db import db, revision
from app.models import Model
from app.privacy import active
from app.provenance import origin_allowed
from app.runtime import node_role

SETTINGS = "study_preview_settings"
SCAN = "study_preview_scan"
CACHE = "study_preview"
DEFAULT = "default"
MAX_ROWS = 5000
MAX_PAGE_BYTES = 1024 * 1024


class Slide(Model):
    title: str = Field(min_length=1, max_length=200)
    bullets: list[str] = Field(min_length=1, max_length=8)


class Drill(Model):
    id: str
    question: str
    options: list[str] = Field(min_length=2, max_length=6)


class PublicPack(Model):
    title: str = Field(max_length=200)
    summary: str = Field(max_length=15000)
    slides: list[Slide] = Field(min_length=1, max_length=15)
    drills: list[Drill] = Field(min_length=1, max_length=15)

    @model_validator(mode="after")
    def unique_drills(self):
        if len({item.id for item in self.drills}) != len(self.drills):
            raise ValueError("Duplicate question IDs")
        return self


class Origin(Model):
    kind: Literal["user", "document"]
    id: str = Field(min_length=1, max_length=128)
    scope: Literal["source", "agent"]
    allowed: StrictBool

    @field_validator("allowed")
    @classmethod
    def positive(cls, value):
        if value is not True:
            raise ValueError("Preview origins must be authorized")
        return value


class Provenance(Model):
    version: Literal[1]
    policy_revision: StrictInt = Field(ge=0, le=9223372036854775807)
    origins: list[Origin] = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def distinct(self):
        if len({(o.kind, o.id, o.scope) for o in self.origins}) != len(self.origins):
            raise ValueError("Duplicate preview origins")
        return self


def _uuid(value):
    try:
        if not isinstance(value, str) or str(UUID(value)) != value:
            raise ValueError()
        return value
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(422, "Invalid preview identifier") from None


class Item(Model):
    task_id: str
    resource_id: str
    allowed: StrictBool
    stale: StrictBool | None = None
    content: PublicPack | None = None
    provenance: Provenance | None = None

    @field_validator("task_id", "resource_id")
    @classmethod
    def ids(cls, value):
        return _uuid(value)

    @model_validator(mode="after")
    def shape(self):
        if self.allowed:
            if self.content is None or self.provenance is None or self.stale is None:
                raise ValueError("Authorized preview requires content and provenance")
        elif self.content is not None or self.provenance is not None or self.stale is not None:
            raise ValueError("Denied preview cannot contain content or provenance")
        return self


class Page(Model):
    revision: StrictInt = Field(ge=0, le=9223372036854775807)
    items: list[Item] = Field(max_length=10)
    next_after: str | None
    has_more: StrictBool

    @model_validator(mode="after")
    def shape(self):
        ids = [item.task_id for item in self.items]
        if ids != sorted(set(ids)):
            raise ValueError("Preview page must be ordered")
        if self.has_more:
            if not ids or self.next_after != ids[-1]:
                raise ValueError("Invalid preview continuation")
        elif self.next_after is not None:
            raise ValueError("Unexpected preview continuation")
        if any(
            item.provenance and item.provenance.policy_revision != self.revision
            for item in self.items
        ):
            raise ValueError("Preview policy revision mismatch")
        return self


class Settings(Model):
    enabled: StrictBool
    ready: StrictBool
    nonce: str
    remote_user_id: str
    last_revision: StrictInt | None = None


class Scan(Model):
    id: str
    nonce: str
    after: str | None = None
    remote_revision: StrictInt | None = Field(default=None, ge=0)
    count: StrictInt = Field(default=0, ge=0, le=MAX_ROWS)


class Cache(Model):
    scan_id: str
    task_id: str
    resource_id: str
    stale: StrictBool | None = None
    content: PublicPack | None = None
    provenance: Provenance | None = None
    reason: Literal["denied", "pending"] | None = None


def _device():
    if node_role() != "device":
        raise HTTPException(409, "Preview cache belongs to a device")


def _load(c, user, kind, ident, model):
    row = c.execute(
        "SELECT payload FROM sync_entities WHERE user_id=? AND entity_type=? AND entity_id=? AND deleted=0",
        (user, kind, ident),
    ).fetchone()
    if not row:
        return None
    try:
        return model.model_validate_json(row["payload"])
    except (ValidationError, ValueError, TypeError):
        raise HTTPException(409, "Preview cache state cannot be verified") from None


def _put(c, user, kind, ident, payload, seq=0, deleted=0):
    c.execute(
        "INSERT INTO sync_entities VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id,entity_type,entity_id) DO UPDATE SET version=excluded.version,seq=excluded.seq,payload=excluded.payload,deleted=excluded.deleted",
        (user, kind, ident, 1, seq, payload.model_dump_json(), deleted),
    )


def _sync_account(c, user, expected=None):
    row = c.execute(
        "SELECT enabled,remote_user_id FROM sync_settings WHERE user_id=?", (user,)
    ).fetchone()
    if (
        not row
        or row["enabled"] != 1
        or (expected is not None and row["remote_user_id"] != expected)
    ):
        raise HTTPException(403, "Synchronization permission changed")
    return row["remote_user_id"]


def invalidate_for_sync_change(c, user):
    """Hide old previews until a complete scan after sync permission changes."""
    setting = _load(c, user, SETTINGS, DEFAULT, Settings)
    if not setting:
        return
    setting.ready = False
    setting.nonce = str(uuid4())
    _put(c, user, SETTINGS, DEFAULT, setting)
    c.execute(
        "DELETE FROM sync_entities WHERE user_id=? AND entity_type=? AND entity_id=?",
        (user, SCAN, DEFAULT),
    )


def configure(user, enabled, acknowledge, clear_cached=False):
    _device()
    if type(enabled) is not bool or type(acknowledge) is not bool or type(clear_cached) is not bool:
        raise HTTPException(422, "Invalid preview setting")
    if enabled and not acknowledge:
        raise HTTPException(422, "Confirm offline storage of public previews")
    if enabled and clear_cached:
        raise HTTPException(422, "Clear the cache while disabling previews")
    with db(write=True) as c:
        revision(c, user)
        old = _load(c, user, SETTINGS, DEFAULT, Settings)
        if enabled:
            remote = _uuid(_sync_account(c, user))
            if old and old.enabled and old.remote_user_id == remote:
                return {"enabled": True, "ready": old.ready, "cleared": False}
        else:
            remote = old.remote_user_id if old else ""
        value = Settings(
            enabled=enabled,
            ready=False,
            nonce=str(uuid4()),
            remote_user_id=remote,
            last_revision=old.last_revision if old else None,
        )
        _put(c, user, SETTINGS, DEFAULT, value)
        c.execute(
            "DELETE FROM sync_entities WHERE user_id=? AND entity_type=? AND entity_id=?",
            (user, SCAN, DEFAULT),
        )
        if clear_cached:
            c.execute("DELETE FROM sync_entities WHERE user_id=? AND entity_type=?", (user, CACHE))
        return {"enabled": enabled, "ready": False, "cleared": clear_cached}


def prepare(user, remote_user_id):
    _device()
    remote_user_id = _uuid(remote_user_id)
    with db(read_only=True) as c:
        active(c, user)
        setting = _load(c, user, SETTINGS, DEFAULT, Settings)
        if not setting or not setting.enabled:
            return None
    with db(write=True) as c:
        revision(c, user)
        setting = _load(c, user, SETTINGS, DEFAULT, Settings)
        if not setting or not setting.enabled:
            return None
        _sync_account(c, user, remote_user_id)
        if setting.remote_user_id != remote_user_id:
            raise HTTPException(403, "Preview account changed")
        scan = _load(c, user, SCAN, DEFAULT, Scan)
        if not scan:
            scan = Scan(id=str(uuid4()), nonce=setting.nonce)
            _put(c, user, SCAN, DEFAULT, scan)
        if scan.nonce != setting.nonce:
            raise HTTPException(409, "Preview scan cannot be verified")
        return {"after": scan.after, "ticket": scan.model_dump(mode="json")}


def mark_server_unsupported(user, remote_user_id):
    """Do not present old copies as synchronized after a server downgrade."""
    _device()
    remote_user_id = _uuid(remote_user_id)
    with db(read_only=True) as c:
        active(c, user)
        setting = _load(c, user, SETTINGS, DEFAULT, Settings)
        if not setting or not setting.enabled:
            return False
    with db(write=True) as c:
        revision(c, user)
        setting = _load(c, user, SETTINGS, DEFAULT, Settings)
        if not setting or not setting.enabled:
            return False
        _sync_account(c, user, remote_user_id)
        if setting.remote_user_id != remote_user_id:
            raise HTTPException(403, "Preview account changed")
        invalidate_for_sync_change(c, user)
        return True


def _origins_state(c, user, provenance):
    """Missing evidence is pending; an explicit deny or tombstone is denied."""
    state = "allowed"
    for origin in provenance.origins:
        args = (user, origin.kind, origin.id, origin.scope)
        if c.execute(
            "SELECT 1 FROM origin_tombstones WHERE user_id=? AND origin_kind=? AND origin_id=?",
            args[:3],
        ).fetchone():
            return "denied"
        authority = c.execute(
            "SELECT allowed,policy_revision FROM origin_authorizations WHERE user_id=? AND origin_kind=? AND origin_id=? AND scope=?",
            args,
        ).fetchone()
        if authority and authority["allowed"] != 1:
            return "denied"
        if not authority:
            state = "pending"
            continue
        if authority["policy_revision"] > provenance.policy_revision:
            state = "pending"
            continue
        kind = "task" if origin.kind == "user" else "document"
        current = c.execute(
            "SELECT seq,deleted FROM sync_entities WHERE user_id=? AND entity_type=? AND entity_id=?",
            (user, kind, origin.id),
        ).fetchone()
        if not current or current["deleted"] or current["seq"] > provenance.policy_revision:
            state = "pending"
            continue
        if c.execute(
            "SELECT 1 FROM sync_outbox WHERE user_id=? AND entity_type=? AND entity_id=? UNION ALL SELECT 1 FROM sync_conflicts WHERE user_id=? AND entity_type=? AND entity_id=? LIMIT 1",
            (user, kind, origin.id, user, kind, origin.id),
        ).fetchone():
            state = "pending"
            continue
        if origin.kind == "user":
            if not c.execute(
                "SELECT 1 FROM tasks WHERE user_id=? AND id=?", (user, origin.id)
            ).fetchone():
                state = "pending"
                continue
        else:
            document = c.execute(
                "SELECT p.ai_allowed FROM documents d LEFT JOIN document_policy p ON p.user_id=d.user_id AND p.document_id=d.id WHERE d.user_id=? AND d.id=?",
                (user, origin.id),
            ).fetchone()
            if not document or document["ai_allowed"] is None:
                state = "pending"
                continue
            if document["ai_allowed"] != 1:
                return "denied"
        if not origin_allowed(c, user, origin.model_dump(exclude={"allowed"})):
            return "denied"
    return state


def _restart(c, user, setting, last_revision=None):
    setting.ready = False
    if last_revision is not None:
        setting.last_revision = last_revision
    _put(c, user, SETTINGS, DEFAULT, setting)
    scan = Scan(id=str(uuid4()), nonce=setting.nonce)
    _put(c, user, SCAN, DEFAULT, scan)


def commit(user, remote_user_id, ticket, server_response):
    _device()
    remote_user_id = _uuid(remote_user_id)
    try:
        if (
            len(json.dumps(server_response, ensure_ascii=False, separators=(",", ":")).encode())
            > MAX_PAGE_BYTES
        ):
            raise ValueError()
        expected = Scan.model_validate(ticket)
        page = Page.model_validate(server_response)
    except (ValidationError, ValueError, TypeError, OverflowError):
        raise HTTPException(502, "Invalid study preview response") from None
    with db(write=True) as c:
        revision(c, user)
        setting = _load(c, user, SETTINGS, DEFAULT, Settings)
        _sync_account(c, user, remote_user_id)
        if (
            not setting
            or not setting.enabled
            or setting.remote_user_id != remote_user_id
            or setting.nonce != expected.nonce
        ):
            raise HTTPException(403, "Preview permission changed")
        scan = _load(c, user, SCAN, DEFAULT, Scan)
        if not scan or scan != expected:
            return {"status": "stale", "has_more": True}
        if (scan.after and any(item.task_id <= scan.after for item in page.items)) or (
            scan.after and not page.items and page.has_more
        ):
            raise HTTPException(502, "Invalid study preview continuation")
        if setting.last_revision is not None and page.revision < setting.last_revision:
            _restart(c, user, setting)
            return {"status": "blocked", "has_more": False}
        if scan.remote_revision is not None and page.revision != scan.remote_revision:
            _restart(c, user, setting)
            return {"status": "restarted", "has_more": True}
        if scan.count + len(page.items) > MAX_ROWS:
            _restart(c, user, setting)
            return {"status": "blocked", "has_more": False}
        scan.remote_revision = page.revision
        for item in page.items:
            prior = c.execute(
                "SELECT seq,deleted,payload FROM sync_entities WHERE user_id=? AND entity_type=? AND entity_id=?",
                (user, CACHE, item.task_id),
            ).fetchone()
            if prior and prior["seq"] > page.revision:
                _restart(c, user, setting)
                return {"status": "blocked", "has_more": False}
            previous = None
            if prior:
                try:
                    previous = Cache.model_validate_json(prior["payload"])
                except (ValidationError, ValueError, TypeError):
                    raise HTTPException(409, "Preview cache cannot be verified") from None
            reason = "denied" if not item.allowed else _origins_state(c, user, item.provenance)
            if (
                prior
                and prior["seq"] == page.revision
                and prior["deleted"]
                and previous.reason == "denied"
            ):
                reason = "denied"
            if (
                prior
                and prior["seq"] == page.revision
                and not prior["deleted"]
                and previous.resource_id != item.resource_id
            ):
                reason = "denied"
            if reason == "allowed":
                entry = Cache(
                    scan_id=scan.id,
                    task_id=item.task_id,
                    resource_id=item.resource_id,
                    stale=item.stale,
                    content=item.content,
                    provenance=item.provenance,
                )
                _put(c, user, CACHE, item.task_id, entry, page.revision)
            else:
                entry = Cache(
                    scan_id=scan.id,
                    task_id=item.task_id,
                    resource_id=item.resource_id,
                    reason=reason,
                )
                _put(c, user, CACHE, item.task_id, entry, page.revision, 1)
        scan.count += len(page.items)
        scan.after = page.next_after
        if page.has_more:
            _put(c, user, SCAN, DEFAULT, scan)
            return {"status": "applied", "has_more": True}
        rows = c.execute(
            "SELECT entity_id,seq,deleted,payload FROM sync_entities WHERE user_id=? AND entity_type=?",
            (user, CACHE),
        ).fetchall()
        for row in rows:
            try:
                entry = Cache.model_validate_json(row["payload"])
            except (ValidationError, ValueError, TypeError):
                raise HTTPException(409, "Preview cache cannot be verified") from None
            if row["seq"] > page.revision:
                _restart(c, user, setting)
                return {"status": "blocked", "has_more": False}
            if entry.scan_id != scan.id:
                entry = Cache(
                    scan_id=scan.id,
                    task_id=entry.task_id,
                    resource_id=entry.resource_id,
                    reason="denied",
                )
                _put(c, user, CACHE, row["entity_id"], entry, page.revision, 1)
        setting.ready = True
        setting.last_revision = page.revision
        _put(c, user, SETTINGS, DEFAULT, setting)
        c.execute(
            "DELETE FROM sync_entities WHERE user_id=? AND entity_type=? AND entity_id=?",
            (user, SCAN, DEFAULT),
        )
        return {"status": "complete", "has_more": False}


def read(user, task_id):
    _device()
    task_id = _uuid(task_id)
    # Serialize the permission and cache snapshot with local sync changes and
    # settings updates. The lock is released before returning to the caller.
    with db(write=True) as c:
        revision(c, user)
        setting = _load(c, user, SETTINGS, DEFAULT, Settings)
        if not setting or not setting.enabled or not setting.ready:
            raise HTTPException(403, "Study preview cache is not ready")
        _sync_account(c, user, setting.remote_user_id)
        if not c.execute(
            "SELECT 1 FROM tasks WHERE user_id=? AND id=?", (user, task_id)
        ).fetchone():
            raise HTTPException(404, "Task not found")
        row = c.execute(
            "SELECT payload FROM sync_entities WHERE user_id=? AND entity_type=? AND entity_id=? AND deleted=0",
            (user, CACHE, task_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Study preview unavailable")
        try:
            entry = Cache.model_validate_json(row["payload"])
        except (ValidationError, ValueError, TypeError):
            raise HTTPException(409, "Study preview cannot be verified") from None
        if (
            entry.task_id != task_id
            or entry.content is None
            or entry.provenance is None
            or entry.stale is None
            or _origins_state(c, user, entry.provenance) != "allowed"
        ):
            raise HTTPException(403, "Study preview access unavailable")
        task_state = c.execute(
            "SELECT seq,deleted FROM sync_entities WHERE user_id=? AND entity_type='task' AND entity_id=?",
            (user, task_id),
        ).fetchone()
        if (
            not task_state
            or task_state["deleted"]
            or task_state["seq"] > entry.provenance.policy_revision
            or c.execute(
                "SELECT 1 FROM sync_outbox WHERE user_id=? AND entity_type IN ('task','resource') AND entity_id=? UNION ALL SELECT 1 FROM sync_conflicts WHERE user_id=? AND entity_type IN ('task','resource') AND entity_id=? LIMIT 1",
                (user, task_id, user, task_id),
            ).fetchone()
        ):
            raise HTTPException(403, "Study preview requires a fresh sync")
        return {
            "task_id": task_id,
            "resource_id": entry.resource_id,
            "stale": entry.stale,
            "content": entry.content.model_dump(mode="json"),
            "offline_copy": True,
        }


def status(user):
    _device()
    with db(read_only=True) as c:
        active(c, user)
        setting = _load(c, user, SETTINGS, DEFAULT, Settings)
        scan = _load(c, user, SCAN, DEFAULT, Scan)
        return {
            "enabled": bool(setting and setting.enabled),
            "ready": bool(setting and setting.enabled and setting.ready),
            "scan_in_progress": bool(scan),
            "last_revision": setting.last_revision if setting else None,
        }
