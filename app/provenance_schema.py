"""Additive provenance and immutable-original pointers, shared by both engines."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS artifact_origins(
 user_id TEXT NOT NULL,artifact_kind TEXT NOT NULL,artifact_id TEXT NOT NULL,
 origin_kind TEXT NOT NULL,origin_id TEXT NOT NULL,scope TEXT NOT NULL,
 PRIMARY KEY(user_id,artifact_kind,artifact_id,origin_kind,origin_id,scope)
);
CREATE INDEX IF NOT EXISTS artifact_origin_reverse ON artifact_origins(user_id,origin_kind,origin_id);
CREATE TABLE IF NOT EXISTS origin_authorizations(
 user_id TEXT NOT NULL,origin_kind TEXT NOT NULL,origin_id TEXT NOT NULL,scope TEXT NOT NULL,
 allowed INTEGER NOT NULL CHECK(allowed IN (0,1)),policy_revision INTEGER NOT NULL CHECK(policy_revision>=0),
 PRIMARY KEY(user_id,origin_kind,origin_id,scope)
);
CREATE TABLE IF NOT EXISTS document_originals(
 user_id TEXT NOT NULL,document_id TEXT NOT NULL,generation TEXT NOT NULL,kind TEXT NOT NULL,
 PRIMARY KEY(user_id,document_id)
);
CREATE TABLE IF NOT EXISTS origin_tombstones(
 user_id TEXT NOT NULL,origin_kind TEXT NOT NULL,origin_id TEXT NOT NULL,
 PRIMARY KEY(user_id,origin_kind,origin_id)
);
"""
