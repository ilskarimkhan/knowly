"""app/artifact_store.py - Unified versioned ArtifactStore and dirty-node diff engine."""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_log = logging.getLogger("knowly.artifact_store")

VALID_ARTIFACT_TYPES: tuple[str, ...] = (
    "handbook",
    "presentation",
    "document",
    "image",
    "audio",
    "video",
    "study_pack",
)

_ARTIFACT_DDL_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS artifacts(
      artifact_id TEXT PRIMARY KEY,
      user_id TEXT NOT NULL,
      artifact_type TEXT NOT NULL,
      title TEXT NOT NULL DEFAULT '',
      root_prompt TEXT NOT NULL DEFAULT '',
      current_version INTEGER NOT NULL DEFAULT 1,
      current_version_id TEXT NOT NULL DEFAULT '',
      created_at DOUBLE PRECISION NOT NULL,
      updated_at DOUBLE PRECISION NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS artifacts_owner ON artifacts(user_id, updated_at)",
    "CREATE INDEX IF NOT EXISTS artifacts_owner_type ON artifacts(user_id, artifact_type, updated_at)",
    """
    CREATE TABLE IF NOT EXISTS artifact_versions(
      version_id TEXT PRIMARY KEY,
      artifact_id TEXT NOT NULL,
      user_id TEXT NOT NULL,
      version_num INTEGER NOT NULL,
      parent_version_id TEXT NOT NULL DEFAULT '',
      edit_instruction TEXT NOT NULL DEFAULT '',
      spec_json TEXT NOT NULL DEFAULT '{}',
      assets_manifest_json TEXT NOT NULL DEFAULT '{}',
      output_file_path TEXT NOT NULL DEFAULT '',
      output_mime TEXT NOT NULL DEFAULT '',
      metadata_json TEXT NOT NULL DEFAULT '{}',
      created_at DOUBLE PRECISION NOT NULL,
      UNIQUE(artifact_id, version_num)
    )
    """,
    "CREATE INDEX IF NOT EXISTS artifact_versions_artifact ON artifact_versions(artifact_id, version_num)",
)


@dataclass
class ArtifactVersionRecord:
    version_id: str
    artifact_id: str
    user_id: str
    version_num: int
    parent_version_id: str = ""
    edit_instruction: str = ""
    spec: dict[str, Any] = field(default_factory=dict)
    assets_manifest: dict[str, Any] = field(default_factory=dict)
    output_file_path: str = ""
    output_mime: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: float = 0.0


@dataclass
class ArtifactRecord:
    artifact_id: str
    user_id: str
    artifact_type: str
    title: str = ""
    root_prompt: str = ""
    current_version: int = 1
    current_version_id: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    latest_version: ArtifactVersionRecord | None = None


@dataclass
class DirtyNodeDiff:
    unchanged_nodes: list[str] = field(default_factory=list)
    dirty_nodes: list[str] = field(default_factory=list)
    added_nodes: list[str] = field(default_factory=list)
    removed_nodes: list[str] = field(default_factory=list)
    reusable_assets: dict[str, Any] = field(default_factory=dict)


def get_artifact_storage_root() -> Path:
    """Returns the root directory for persisted versioned artifact outputs."""
    override = os.getenv("KNOWLY_ARTIFACTS_DIR", "").strip()
    if override:
        root = Path(override)
    else:
        db_path = os.getenv("KNOWLY_DB", "work/knowly.db").strip() or "work/knowly.db"
        root = Path(db_path).parent / "artifacts"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _sanitize_filename(filename: str) -> str:
    raw_name = Path(str(filename or "artifact.bin").replace("\\", "/")).name
    stem = Path(raw_name).stem
    ext = Path(raw_name).suffix
    clean_stem = re.sub(r"[^A-Za-z0-9_.\-]+", "_", stem).strip("._") or "artifact"
    clean_ext = re.sub(r"[^A-Za-z0-9.]+", "", ext)
    if clean_ext and not clean_ext.startswith("."):
        clean_ext = f".{clean_ext}"
    return f"{clean_stem[:80]}{clean_ext[:16]}"


def save_artifact_blob(
    artifact_id: str,
    version_num: int,
    filename: str,
    data: bytes,
) -> str:
    """Atomically writes binary artifact data under <root>/<artifact_id>/v<version_num>/."""
    safe_id = re.sub(r"[^A-Za-z0-9_\-]+", "_", str(artifact_id or "art"))
    safe_name = _sanitize_filename(filename)
    target_dir = get_artifact_storage_root() / safe_id / f"v{int(version_num)}"
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = (target_dir / safe_name).resolve()
    tmp_path = target_dir / f".tmp_{uuid.uuid4().hex[:8]}_{safe_name}"
    with open(tmp_path, "wb") as fh:
        fh.write(data)
    os.replace(tmp_path, target_path)
    return str(target_path)


def compute_node_hash(payload: Any) -> str:
    """Computes a canonical short SHA-256 digest for dirty-node comparison."""
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:16]


def compute_dirty_nodes(
    prev_nodes: dict[str, Any],
    next_nodes: dict[str, Any],
    prev_manifest: dict[str, Any] | None = None,
) -> DirtyNodeDiff:
    """Compares node specs and validates cached file paths to find reusable vs dirty nodes."""
    diff = DirtyNodeDiff()
    manifest = prev_manifest or {}
    prev_keys = set(prev_nodes.keys())

    for key, next_val in next_nodes.items():
        next_hash = compute_node_hash(next_val)
        if key not in prev_keys:
            diff.added_nodes.append(key)
            diff.dirty_nodes.append(key)
            continue

        manifest_entry = manifest.get(key)
        prev_hash = compute_node_hash(prev_nodes[key])
        if isinstance(manifest_entry, dict) and manifest_entry.get("hash"):
            manifest_hash = str(manifest_entry["hash"])
            # When manifest tracks a node hash, require both spec and manifest hash to match.
            hashes_match = next_hash == prev_hash and next_hash == manifest_hash
        else:
            hashes_match = next_hash == prev_hash

        path_ok = True
        if isinstance(manifest_entry, dict):
            cached_path = str(manifest_entry.get("path") or "").strip()
            if cached_path and not Path(cached_path).is_file():
                path_ok = False

        if hashes_match and path_ok:
            diff.unchanged_nodes.append(key)
            if key in manifest:
                diff.reusable_assets[key] = copy.deepcopy(manifest[key])
        else:
            diff.dirty_nodes.append(key)

    for key in prev_nodes:
        if key not in next_nodes:
            diff.removed_nodes.append(key)

    return diff


def _ensure_artifact_tables(conn: Any) -> None:
    for stmt in _ARTIFACT_DDL_STATEMENTS:
        conn.execute(stmt)


def _decode_json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(str(raw))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _row_to_version(row: Any) -> ArtifactVersionRecord:
    return ArtifactVersionRecord(
        version_id=str(row["version_id"]),
        artifact_id=str(row["artifact_id"]),
        user_id=str(row["user_id"]),
        version_num=int(row["version_num"]),
        parent_version_id=str(row["parent_version_id"] or ""),
        edit_instruction=str(row["edit_instruction"] or ""),
        spec=_decode_json_dict(row["spec_json"]),
        assets_manifest=_decode_json_dict(row["assets_manifest_json"]),
        output_file_path=str(row["output_file_path"] or ""),
        output_mime=str(row["output_mime"] or ""),
        metadata=_decode_json_dict(row["metadata_json"]),
        created_at=float(row["created_at"]),
    )


def _row_to_artifact(
    row: Any,
    latest_version: ArtifactVersionRecord | None = None,
) -> ArtifactRecord:
    return ArtifactRecord(
        artifact_id=str(row["artifact_id"]),
        user_id=str(row["user_id"]),
        artifact_type=str(row["artifact_type"]),
        title=str(row["title"] or ""),
        root_prompt=str(row["root_prompt"] or ""),
        current_version=int(row["current_version"]),
        current_version_id=str(row["current_version_id"] or ""),
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
        latest_version=latest_version,
    )


def _validate_artifact_type(artifact_type: str) -> str:
    norm = str(artifact_type or "").strip().lower()
    if norm not in VALID_ARTIFACT_TYPES:
        raise ValueError(
            f"Unsupported artifact_type={artifact_type!r}; expected one of {VALID_ARTIFACT_TYPES}"
        )
    return norm


def _sync_session_artifact(
    user_id: str,
    artifact_id: str,
    artifact_type: str,
    *,
    title: str = "",
    version_num: int = 1,
) -> None:
    try:
        from app.session_context import record_versioned_artifact

        record_versioned_artifact(
            user_id=user_id,
            artifact_id=artifact_id,
            artifact_type=artifact_type,
            title=title,
            version_num=version_num,
        )
    except Exception as exc:
        _log.debug("Session artifact sync skipped for %s: %s", artifact_id, exc)


def _get_bound_conn() -> Any:
    try:
        from app.session_context import _active_session_db

        return _active_session_db.get()
    except Exception:
        return None


def create_artifact(
    user_id: str,
    artifact_type: str,
    title: str,
    root_prompt: str,
    spec: dict[str, Any],
    *,
    assets_manifest: dict[str, Any] | None = None,
    output_file_path: str = "",
    output_bytes: bytes | None = None,
    output_filename: str = "",
    output_mime: str = "",
    metadata: dict[str, Any] | None = None,
) -> ArtifactRecord:
    """Creates a new versioned artifact (v1) and persists it in SQL storage."""
    eff_user = str(user_id or "default_user").strip() or "default_user"
    eff_type = _validate_artifact_type(artifact_type)
    artifact_id = f"art_{uuid.uuid4().hex[:12]}"
    version_id = f"ver_{uuid.uuid4().hex[:12]}"
    now = time.time()

    resolved_path = str(output_file_path or "").strip()
    if output_bytes is not None and not resolved_path:
        fname = output_filename or f"{eff_type}.bin"
        resolved_path = save_artifact_blob(artifact_id, 1, fname, output_bytes)

    spec_dict = spec if isinstance(spec, dict) else {}
    manifest_dict = assets_manifest if isinstance(assets_manifest, dict) else {}
    meta_dict = metadata if isinstance(metadata, dict) else {}

    spec_json = json.dumps(spec_dict, ensure_ascii=False, default=str)
    manifest_json = json.dumps(manifest_dict, ensure_ascii=False, default=str)
    meta_json = json.dumps(meta_dict, ensure_ascii=False, default=str)

    def _insert(conn: Any) -> None:
        _ensure_artifact_tables(conn)
        conn.execute(
            "INSERT INTO artifacts "
            "(artifact_id, user_id, artifact_type, title, root_prompt, current_version, current_version_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                artifact_id,
                eff_user,
                eff_type,
                str(title or "")[:300],
                str(root_prompt or ""),
                1,
                version_id,
                now,
                now,
            ),
        )
        conn.execute(
            "INSERT INTO artifact_versions "
            "(version_id, artifact_id, user_id, version_num, parent_version_id, edit_instruction, "
            "spec_json, assets_manifest_json, output_file_path, output_mime, metadata_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                version_id,
                artifact_id,
                eff_user,
                1,
                "",
                "",
                spec_json,
                manifest_json,
                resolved_path,
                str(output_mime or ""),
                meta_json,
                now,
            ),
        )

    bound = _get_bound_conn()
    if bound is not None:
        _insert(bound)
    else:
        from app.db import db

        with db(write=True) as c:
            _insert(c)

    _sync_session_artifact(eff_user, artifact_id, eff_type, title=str(title or ""), version_num=1)

    ver_rec = ArtifactVersionRecord(
        version_id=version_id,
        artifact_id=artifact_id,
        user_id=eff_user,
        version_num=1,
        parent_version_id="",
        edit_instruction="",
        spec=copy.deepcopy(spec_dict),
        assets_manifest=copy.deepcopy(manifest_dict),
        output_file_path=resolved_path,
        output_mime=str(output_mime or ""),
        metadata=copy.deepcopy(meta_dict),
        created_at=now,
    )
    return ArtifactRecord(
        artifact_id=artifact_id,
        user_id=eff_user,
        artifact_type=eff_type,
        title=str(title or "")[:300],
        root_prompt=str(root_prompt or ""),
        current_version=1,
        current_version_id=version_id,
        created_at=now,
        updated_at=now,
        latest_version=ver_rec,
    )


def append_version(
    artifact_id: str,
    user_id: str,
    edit_instruction: str,
    spec: dict[str, Any],
    *,
    assets_manifest: dict[str, Any] | None = None,
    output_file_path: str = "",
    output_bytes: bytes | None = None,
    output_filename: str = "",
    output_mime: str = "",
    metadata: dict[str, Any] | None = None,
    parent_version_id: str = "",
    title: str | None = None,
) -> ArtifactVersionRecord:
    """Appends a new incremental version to an existing artifact owned by user_id."""
    eff_user = str(user_id or "default_user").strip() or "default_user"
    version_id = f"ver_{uuid.uuid4().hex[:12]}"
    now = time.time()

    spec_dict = spec if isinstance(spec, dict) else {}
    manifest_dict = assets_manifest if isinstance(assets_manifest, dict) else {}
    meta_dict = metadata if isinstance(metadata, dict) else {}

    spec_json = json.dumps(spec_dict, ensure_ascii=False, default=str)
    manifest_json = json.dumps(manifest_dict, ensure_ascii=False, default=str)
    meta_json = json.dumps(meta_dict, ensure_ascii=False, default=str)

    result_holder: dict[str, Any] = {}

    def _update(conn: Any) -> None:
        _ensure_artifact_tables(conn)
        row = conn.execute(
            "SELECT * FROM artifacts WHERE artifact_id=?",
            (artifact_id,),
        ).fetchone()
        if not row:
            raise ValueError(f"Artifact not found: {artifact_id}")
        if str(row["user_id"]) != eff_user:
            raise ValueError(f"Artifact {artifact_id} is not owned by user {eff_user}")

        next_version = int(row["current_version"]) + 1
        eff_parent = str(parent_version_id or row["current_version_id"] or "")
        eff_title = str(row["title"] if title is None else title)[:300]
        eff_type = str(row["artifact_type"])

        resolved_path = str(output_file_path or "").strip()
        if output_bytes is not None and not resolved_path:
            fname = output_filename or f"{eff_type}.bin"
            resolved_path = save_artifact_blob(artifact_id, next_version, fname, output_bytes)

        conn.execute(
            "INSERT INTO artifact_versions "
            "(version_id, artifact_id, user_id, version_num, parent_version_id, edit_instruction, "
            "spec_json, assets_manifest_json, output_file_path, output_mime, metadata_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                version_id,
                artifact_id,
                eff_user,
                next_version,
                eff_parent,
                str(edit_instruction or ""),
                spec_json,
                manifest_json,
                resolved_path,
                str(output_mime or ""),
                meta_json,
                now,
            ),
        )
        conn.execute(
            "UPDATE artifacts SET current_version=?, current_version_id=?, title=?, updated_at=? "
            "WHERE artifact_id=?",
            (next_version, version_id, eff_title, now, artifact_id),
        )
        result_holder["version_num"] = next_version
        result_holder["parent_version_id"] = eff_parent
        result_holder["resolved_path"] = resolved_path
        result_holder["artifact_type"] = eff_type
        result_holder["title"] = eff_title

    bound = _get_bound_conn()
    if bound is not None:
        _update(bound)
    else:
        from app.db import db

        with db(write=True) as c:
            _update(c)

    _sync_session_artifact(
        eff_user,
        artifact_id,
        result_holder["artifact_type"],
        title=result_holder["title"],
        version_num=result_holder["version_num"],
    )

    return ArtifactVersionRecord(
        version_id=version_id,
        artifact_id=artifact_id,
        user_id=eff_user,
        version_num=result_holder["version_num"],
        parent_version_id=result_holder["parent_version_id"],
        edit_instruction=str(edit_instruction or ""),
        spec=copy.deepcopy(spec_dict),
        assets_manifest=copy.deepcopy(manifest_dict),
        output_file_path=result_holder["resolved_path"],
        output_mime=str(output_mime or ""),
        metadata=copy.deepcopy(meta_dict),
        created_at=now,
    )


def get_artifact(
    artifact_id: str,
    user_id: str | None = None,
    version_num: int | None = None,
) -> ArtifactRecord | None:
    """Fetches an artifact record and either a specific version or the current version."""

    def _query(conn: Any) -> ArtifactRecord | None:
        row = conn.execute(
            "SELECT * FROM artifacts WHERE artifact_id=?",
            (artifact_id,),
        ).fetchone()
        if not row:
            return None
        if user_id is not None and str(row["user_id"]) != str(user_id):
            return None

        target_ver = int(row["current_version"]) if version_num is None else int(version_num)
        v_row = conn.execute(
            "SELECT * FROM artifact_versions WHERE artifact_id=? AND version_num=?",
            (artifact_id, target_ver),
        ).fetchone()
        if version_num is not None and not v_row:
            return None
        return _row_to_artifact(row, _row_to_version(v_row) if v_row else None)

    try:
        bound = _get_bound_conn()
        if bound is not None:
            return _query(bound)
        from app.db import db

        with db(read_only=True) as c:
            return _query(c)
    except Exception as exc:
        _log.debug("get_artifact failed for %s: %s", artifact_id, exc)
        return None


def list_user_artifacts(
    user_id: str,
    artifact_type: str | None = None,
    limit: int = 20,
) -> list[ArtifactRecord]:
    """Lists artifacts owned by user_id from newest to oldest, attaching their latest version."""
    eff_user = str(user_id or "default_user").strip() or "default_user"
    eff_limit = max(1, min(100, int(limit)))
    eff_type = _validate_artifact_type(artifact_type) if artifact_type else None

    def _query(conn: Any) -> list[ArtifactRecord]:
        if eff_type:
            rows = conn.execute(
                "SELECT * FROM artifacts WHERE user_id=? AND artifact_type=? "
                "ORDER BY updated_at DESC LIMIT ?",
                (eff_user, eff_type, eff_limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM artifacts WHERE user_id=? ORDER BY updated_at DESC LIMIT ?",
                (eff_user, eff_limit),
            ).fetchall()

        records: list[ArtifactRecord] = []
        for row in rows:
            v_row = conn.execute(
                "SELECT * FROM artifact_versions WHERE version_id=?",
                (row["current_version_id"],),
            ).fetchone()
            records.append(_row_to_artifact(row, _row_to_version(v_row) if v_row else None))
        return records

    try:
        bound = _get_bound_conn()
        if bound is not None:
            return _query(bound)
        from app.db import db

        with db(read_only=True) as c:
            return _query(c)
    except Exception as exc:
        _log.debug("list_user_artifacts failed for %s: %s", eff_user, exc)
        return []


def list_artifact_versions(
    artifact_id: str,
    user_id: str | None = None,
) -> list[ArtifactVersionRecord]:
    """Lists all versions of an artifact ordered by version_num ascending."""

    def _query(conn: Any) -> list[ArtifactVersionRecord]:
        art_row = conn.execute(
            "SELECT user_id FROM artifacts WHERE artifact_id=?",
            (artifact_id,),
        ).fetchone()
        if not art_row:
            return []
        if user_id is not None and str(art_row["user_id"]) != str(user_id):
            return []
        rows = conn.execute(
            "SELECT * FROM artifact_versions WHERE artifact_id=? ORDER BY version_num ASC",
            (artifact_id,),
        ).fetchall()
        return [_row_to_version(r) for r in rows]

    try:
        bound = _get_bound_conn()
        if bound is not None:
            return _query(bound)
        from app.db import db

        with db(read_only=True) as c:
            return _query(c)
    except Exception as exc:
        _log.debug("list_artifact_versions failed for %s: %s", artifact_id, exc)
        return []


def rollback_artifact(
    artifact_id: str,
    user_id: str,
    target_version_num: int,
) -> ArtifactVersionRecord:
    """Non-destructively rolls back an artifact by appending a new version from target_version_num."""
    eff_user = str(user_id or "default_user").strip() or "default_user"
    art = get_artifact(artifact_id, user_id=eff_user, version_num=int(target_version_num))
    if not art or not art.latest_version:
        raise ValueError(
            f"Target version v{target_version_num} not found for artifact {artifact_id} (user={eff_user})"
        )
    target = art.latest_version
    merged_meta = copy.deepcopy(target.metadata)
    merged_meta["rolled_back_from_version"] = int(target_version_num)
    return append_version(
        artifact_id=artifact_id,
        user_id=eff_user,
        edit_instruction=f"Rollback to v{int(target_version_num)}",
        spec=target.spec,
        assets_manifest=target.assets_manifest,
        output_file_path=target.output_file_path,
        output_mime=target.output_mime,
        metadata=merged_meta,
    )


def get_latest_artifact_for_user(
    user_id: str,
    artifact_type: str | None = None,
) -> ArtifactRecord | None:
    """Returns the most recently updated artifact for user_id (optionally filtered by type)."""
    items = list_user_artifacts(user_id, artifact_type=artifact_type, limit=1)
    return items[0] if items else None
