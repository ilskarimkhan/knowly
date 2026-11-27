"""app/brain_schema.py - Durable SQL schema for Brain proposals, session contexts, and MCDA matrices."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS brain_proposals(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  created_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS brain_proposals_owner ON brain_proposals(user_id, status);

CREATE TABLE IF NOT EXISTS user_session_contexts(
  user_id TEXT PRIMARY KEY,
  payload_json TEXT NOT NULL,
  updated_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS smart_choice_matrices(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS smart_choice_matrices_owner ON smart_choice_matrices(user_id, created_at);

CREATE TABLE IF NOT EXISTS user_memory_facts(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  fact_key TEXT NOT NULL,
  fact_value TEXT NOT NULL,
  category TEXT NOT NULL DEFAULT 'profile',
  updated_at DOUBLE PRECISION NOT NULL,
  UNIQUE(user_id, fact_key)
);
CREATE INDEX IF NOT EXISTS user_memory_facts_owner ON user_memory_facts(user_id, updated_at);

CREATE TABLE IF NOT EXISTS media_asset_cache(
  cache_key TEXT PRIMARY KEY,
  media_type TEXT NOT NULL,
  query TEXT NOT NULL,
  source_name TEXT NOT NULL,
  source_url TEXT NOT NULL,
  attribution TEXT NOT NULL,
  metadata_json TEXT NOT NULL,
  local_path TEXT NOT NULL DEFAULT '',
  content_hash TEXT NOT NULL DEFAULT '',
  created_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS media_asset_cache_created ON media_asset_cache(media_type, created_at);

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
);
CREATE INDEX IF NOT EXISTS artifacts_owner ON artifacts(user_id, updated_at);
CREATE INDEX IF NOT EXISTS artifacts_owner_type ON artifacts(user_id, artifact_type, updated_at);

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
);
CREATE INDEX IF NOT EXISTS artifact_versions_artifact ON artifact_versions(artifact_id, version_num);
"""
