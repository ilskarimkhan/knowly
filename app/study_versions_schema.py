"""Archived immutable study packs and idempotent regeneration receipts."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS study_pack_versions(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,task_id TEXT NOT NULL,content TEXT NOT NULL,
 archived_at TEXT NOT NULL,UNIQUE(user_id,id),
 FOREIGN KEY(user_id,task_id) REFERENCES tasks(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS study_pack_versions_task ON study_pack_versions(user_id,task_id,archived_at DESC,id DESC);
CREATE TABLE IF NOT EXISTS study_pack_attempts(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,resource_id TEXT NOT NULL,question_id TEXT NOT NULL,
 request_id TEXT NOT NULL,correct INTEGER NOT NULL,created_at TEXT NOT NULL,
 UNIQUE(user_id,request_id),
 FOREIGN KEY(user_id,resource_id) REFERENCES study_pack_versions(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS study_pack_attempts_resource ON study_pack_attempts(user_id,resource_id,created_at DESC,id DESC);
CREATE TABLE IF NOT EXISTS study_pack_regenerations(
 user_id TEXT NOT NULL,request_id TEXT NOT NULL,task_id TEXT NOT NULL,old_resource_id TEXT NOT NULL,
 provider TEXT NOT NULL,new_resource_id TEXT NOT NULL,PRIMARY KEY(user_id,request_id),
 FOREIGN KEY(user_id,task_id) REFERENCES tasks(user_id,id) ON DELETE CASCADE
);
"""
