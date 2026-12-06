"""Durable, many-to-many origins. Missing/deleted origins never become permission.

Revocation gates future inference, proposal application and queued delivery. It
cannot retract data already delivered to a client or external provider.
"""

import json
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException

# New source modes require their own permission design before AI use.
AI_MESSAGE_MODES = frozenset({"source", "agent"})


def normalize(origins):
    if not isinstance(origins, list) or len(origins) > 4096:
        raise HTTPException(409, "Stored provenance cannot be verified")
    result = set()
    for origin in origins:
        if (
            not isinstance(origin, dict)
            or origin.get("kind") not in ("document", "message", "user", "unverified")
            or not isinstance(origin.get("id"), str)
            or not origin["id"]
            or len(origin["id"]) > 128
            or origin.get("scope") not in ("source", "agent")
        ):
            raise HTTPException(409, "Stored provenance cannot be verified")
        result.add((origin["kind"], origin["id"], origin["scope"]))
    if len(result) > 256:
        raise HTTPException(409, "Context has too many distinct origins")
    return [{"kind": kind, "id": ident, "scope": scope} for kind, ident, scope in sorted(result)]


def document_origin(ident, scope="agent"):
    return {"kind": "document", "id": ident, "scope": scope}


def document_agent_origins(c, user, ident):
    inherited = [
        origin
        for origin in origins_for(c, user, "document", ident)
        if not (
            origin["kind"] == "document" and origin["id"] == ident and origin["scope"] == "source"
        )
    ]
    return normalize(inherited + [document_origin(ident)])


def retire_origin(c, user, kind, ident):
    # Recreating the same content ID must not reauthorize old derived text.
    c.execute(
        "INSERT INTO origin_tombstones VALUES(?,?,?) ON CONFLICT DO NOTHING", (user, kind, ident)
    )


def add_origins(c, user, kind, ident, origins):
    for origin in normalize(origins):
        c.execute(
            "INSERT INTO artifact_origins VALUES(?,?,?,?,?,?) ON CONFLICT DO NOTHING",
            (user, kind, ident, origin["kind"], origin["id"], origin["scope"]),
        )


def origins_for(c, user, kind, ident):
    origins = [
        {"kind": r["origin_kind"], "id": r["origin_id"], "scope": r["scope"]}
        for r in c.execute(
            "SELECT origin_kind,origin_id,scope FROM artifact_origins WHERE user_id=? AND artifact_kind=? AND artifact_id=?",
            (user, kind, ident),
        ).fetchall()
    ]
    if kind == "document":
        origins.append(document_origin(ident, "source"))
    elif kind == "message":
        origins.append({"kind": "message", "id": ident, "scope": "source"})
        attachment_id = str(uuid5(NAMESPACE_URL, "knowly:" + user + ":" + ident))
        field = (
            "payload::jsonb->>'message_id'"
            if c.postgres
            else "json_extract(payload,'$.message_id')"
        )
        if (
            c.execute(
                "SELECT 1 FROM documents WHERE user_id=? AND id=?", (user, attachment_id)
            ).fetchone()
            or c.execute(
                "SELECT 1 FROM jobs WHERE user_id=? AND kind='attachment' AND " + field + "=?",
                (user, ident),
            ).fetchone()
        ):
            origins.append(document_origin(attachment_id, "source"))
    elif kind == "task":
        for row in c.execute(
            "SELECT document_id FROM task_lineage WHERE user_id=? AND task_id=?", (user, ident)
        ).fetchall():
            origins.append(document_origin(row["document_id"]))
        row = c.execute(
            "SELECT message_id FROM tasks WHERE user_id=? AND id=?", (user, ident)
        ).fetchone()
        if row and row["message_id"]:
            origins.extend(origins_for(c, user, "message", row["message_id"]))
        # Recover only account-owned, explicitly recorded legacy application IDs.
        if not origins:
            for proposal in c.execute(
                "SELECT p.actions,d.applied_task_ids FROM proposals p JOIN proposal_details d ON d.proposal_id=p.id AND d.user_id=p.user_id WHERE p.user_id=? AND p.status='applied'",
                (user,),
            ).fetchall():
                if ident in json.loads(proposal["applied_task_ids"]):
                    envelope = json.loads(proposal["actions"])
                    related = (
                        envelope.get("context_documents") if isinstance(envelope, dict) else None
                    )
                    if isinstance(related, list) and related:
                        origins.extend(document_origin(doc) for doc in related)
            if not origins:
                origins.append({"kind": "unverified", "id": ident, "scope": "source"})
    return normalize(origins)


def source_allowed(c, user, source_id, channel, scope):
    row = c.execute(
        "SELECT s.channels,o.enabled,o.agent_channels FROM sources s LEFT JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id WHERE s.id=? AND s.user_id=?",
        (source_id, user),
    ).fetchone()
    return bool(
        row
        and row["enabled"] == 1
        and channel in json.loads(row["channels"])
        and (
            scope != "agent"
            or (row["agent_channels"] and channel in json.loads(row["agent_channels"]))
        )
    )


def origin_allowed(c, user, origin, checking=None):
    from app.runtime import node_role

    kind, ident, scope = origin["kind"], origin["id"], origin["scope"]
    if c.execute(
        "SELECT 1 FROM origin_tombstones WHERE user_id=? AND origin_kind=? AND origin_id=?",
        (user, kind, ident),
    ).fetchone():
        return False
    checking = set(checking or ())
    if kind == "message":
        if ident in checking:
            return False
        checking.add(ident)
    if kind == "unverified":
        return False
    if node_role() == "device":
        authority = c.execute(
            "SELECT allowed FROM origin_authorizations WHERE user_id=? AND origin_kind=? AND origin_id=? AND scope=?",
            (user, kind, ident, scope),
        ).fetchone()
        if authority:
            if kind == "message":
                # A synced grant does not authorize a new or unknown source mode.
                detail = c.execute(
                    "SELECT mode FROM message_details WHERE user_id=? AND message_id=?",
                    (user, ident),
                ).fetchone()
                if detail and detail["mode"] not in AI_MESSAGE_MODES:
                    return False
            if kind == "document":
                local = c.execute(
                    "SELECT p.ai_allowed FROM documents d JOIN document_policy p ON p.document_id=d.id AND p.user_id=d.user_id WHERE d.user_id=? AND d.id=?",
                    (user, ident),
                ).fetchone()
                if not local or not local["ai_allowed"]:
                    return False
            if not authority["allowed"]:
                return False
            if kind == "message":
                return all(
                    origin_allowed(c, user, item, checking)
                    for item in origins_for(c, user, "message", ident)
                    if not (item["kind"] == "message" and item["id"] == ident)
                )
            return True
    if kind == "user":
        return bool(
            c.execute("SELECT 1 FROM tasks WHERE user_id=? AND id=?", (user, ident)).fetchone()
        )
    if kind == "document":
        row = c.execute(
            "SELECT p.ai_allowed,p.source_id,p.channel_id FROM documents d LEFT JOIN document_policy p ON p.document_id=d.id AND p.user_id=d.user_id WHERE d.id=? AND d.user_id=?",
            (ident, user),
        ).fetchone()
        return bool(
            row
            and row["ai_allowed"] == 1
            and (
                not row["source_id"]
                or source_allowed(c, user, row["source_id"], row["channel_id"], scope)
            )
        )
    row = c.execute(
        "SELECT m.source_id,d.channel_id,d.mode FROM messages m JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id WHERE m.id=? AND m.user_id=?",
        (ident, user),
    ).fetchone()
    # New connector modes need explicit permission handling, not implicit
    # authorization inherited from ordinary source/channel membership.
    if row and row["mode"] not in AI_MESSAGE_MODES:
        return False
    if not row or not source_allowed(
        c, user, row["source_id"], row["channel_id"], "agent" if row["mode"] == "agent" else scope
    ):
        return False
    return all(
        origin_allowed(c, user, item, checking)
        for item in origins_for(c, user, "message", ident)
        if not (item["kind"] == "message" and item["id"] == ident)
    )


def allowed(c, user, origins):
    return all(origin_allowed(c, user, origin) for origin in normalize(origins))


def require(c, user, origins):
    if not allowed(c, user, origins):
        raise HTTPException(403, {"code": "DOCUMENT_PERMISSION_REQUIRED"})


def response_origins(result):
    if "context_origins" in result:
        return normalize(result["context_origins"])
    related = result.get("context_documents")
    if isinstance(related, list) and related:
        return normalize([document_origin(ident) for ident in related])
    # A legacy empty document list does not establish task/message provenance.
    return [{"kind": "unverified", "id": "legacy-response", "scope": "source"}]


class Reader:
    """One transaction's policy view; avoids per-task network reads for manual tasks.

    Never reuse across awaits/transactions: revocation requires a fresh reader.
    """

    def __init__(self, c, user):
        self.c, self.user, self.cache, self.tasks = c, user, {}, {}
        self.lineage, self.task_messages = {}, {}
        self.owned = {
            r["id"] for r in c.execute("SELECT id FROM tasks WHERE user_id=?", (user,)).fetchall()
        }
        self.retired = {
            (r["origin_kind"], r["origin_id"])
            for r in c.execute(
                "SELECT origin_kind,origin_id FROM origin_tombstones WHERE user_id=?", (user,)
            ).fetchall()
        }
        for row in c.execute(
            "SELECT artifact_id,origin_kind,origin_id,scope FROM artifact_origins WHERE user_id=? AND artifact_kind='task'",
            (user,),
        ).fetchall():
            self.tasks.setdefault(row["artifact_id"], []).append(
                {"kind": row["origin_kind"], "id": row["origin_id"], "scope": row["scope"]}
            )
        for row in c.execute(
            "SELECT task_id,document_id FROM task_lineage WHERE user_id=?",
            (user,),
        ).fetchall():
            self.lineage.setdefault(row["task_id"], []).append(document_origin(row["document_id"]))
        for row in c.execute(
            "SELECT id,message_id FROM tasks WHERE user_id=? AND message_id IS NOT NULL",
            (user,),
        ).fetchall():
            if row["message_id"]:
                self.task_messages[row["id"]] = row["message_id"]

    def for_task(self, ident):
        combined = []
        if ident in self.tasks:
            combined.extend(self.tasks[ident])
        if ident in self.lineage:
            combined.extend(self.lineage[ident])
        if ident in self.task_messages:
            combined.extend(origins_for(self.c, self.user, "message", self.task_messages[ident]))
        return normalize(combined) if combined else origins_for(self.c, self.user, "task", ident)

    def allowed(self, origins):
        for origin in normalize(origins):
            key = (origin["kind"], origin["id"], origin["scope"])
            if key not in self.cache:
                self.cache[key] = (
                    (origin["id"] in self.owned and ("user", origin["id"]) not in self.retired)
                    if origin["kind"] == "user"
                    else origin_allowed(self.c, self.user, origin)
                )
            if not self.cache[key]:
                return False
        return True

    def require(self, origins):
        if not self.allowed(origins):
            raise HTTPException(403, {"code": "DOCUMENT_PERMISSION_REQUIRED"})


def snapshot_origins(c, user, kind, ident):
    row = c.execute("SELECT revision FROM user_state WHERE user_id=?", (user,)).fetchone()
    result = {
        "version": 1,
        "policy_revision": row["revision"] if row else 0,
        "origins": [
            {**origin, "allowed": origin_allowed(c, user, origin)}
            for origin in origins_for(c, user, kind, ident)
        ],
    }
    if kind == "document":
        result["policies"] = [
            {
                **document_origin(ident, scope),
                "allowed": origin_allowed(c, user, document_origin(ident, scope)),
            }
            for scope in ("source", "agent")
        ]
    return result


def apply_origins(c, user, kind, ident, envelope, authoritative=False):
    if (
        not isinstance(envelope, dict)
        or envelope.get("version") != 1
        or type(envelope.get("policy_revision")) is not int
        or envelope["policy_revision"] < 0
        or not isinstance(envelope.get("origins"), list)
        or not isinstance(envelope.get("policies", []), list)
        or len(envelope["origins"]) > 256
        or len(envelope.get("policies", [])) > 256
        or any(
            not isinstance(o, dict) or type(o.get("allowed")) is not bool
            for o in envelope["origins"] + envelope.get("policies", [])
        )
    ):
        raise HTTPException(409, "Sync provenance upgrade required")
    if len(json.dumps(envelope).encode()) > 65536:
        raise HTTPException(413, "Sync provenance exceeds size limit")
    origins = normalize(envelope["origins"])
    normalize(envelope.get("policies", []))
    add_origins(c, user, kind, ident, origins)
    if authoritative:
        from app.runtime import node_role

        if node_role() != "device":
            raise HTTPException(403, "Only devices accept remote policy authority")
        for origin in envelope["origins"] + envelope.get("policies", []):
            c.execute(
                "INSERT INTO origin_authorizations VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,origin_kind,origin_id,scope) DO UPDATE SET allowed=excluded.allowed,policy_revision=excluded.policy_revision WHERE origin_authorizations.policy_revision<excluded.policy_revision OR (origin_authorizations.policy_revision=excluded.policy_revision AND excluded.allowed=0)",
                (
                    user,
                    origin["kind"],
                    origin["id"],
                    origin["scope"],
                    int(origin["allowed"]),
                    envelope["policy_revision"],
                ),
            )
