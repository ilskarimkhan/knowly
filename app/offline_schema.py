"""Portable tables used by both the device cache and the canonical server database."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS runtime_preferences(user_id TEXT PRIMARY KEY,mode TEXT NOT NULL,age_group TEXT NOT NULL,country TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cloud_grants(user_id TEXT NOT NULL,provider TEXT NOT NULL,purpose TEXT NOT NULL,expires_at DOUBLE PRECISION NOT NULL,PRIMARY KEY(user_id,provider,purpose));
CREATE TABLE IF NOT EXISTS document_policy(user_id TEXT NOT NULL,document_id TEXT PRIMARY KEY,ai_allowed INTEGER NOT NULL DEFAULT 1,source_id TEXT,channel_id TEXT);
CREATE TABLE IF NOT EXISTS local_vectors(user_id TEXT NOT NULL,chunk_id TEXT NOT NULL,model TEXT NOT NULL,embedding TEXT NOT NULL,PRIMARY KEY(user_id,chunk_id,model));
CREATE TABLE IF NOT EXISTS sync_entities(user_id TEXT NOT NULL,entity_type TEXT NOT NULL,entity_id TEXT NOT NULL,version INTEGER NOT NULL,seq INTEGER NOT NULL,payload TEXT NOT NULL,deleted INTEGER NOT NULL,PRIMARY KEY(user_id,entity_type,entity_id));
CREATE TABLE IF NOT EXISTS sync_outbox(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,entity_type TEXT NOT NULL,entity_id TEXT NOT NULL,base_version INTEGER NOT NULL,payload TEXT NOT NULL,deleted INTEGER NOT NULL,UNIQUE(user_id,entity_type,entity_id));
CREATE TABLE IF NOT EXISTS sync_receipts(user_id TEXT NOT NULL,operation_id TEXT NOT NULL,fingerprint TEXT NOT NULL,response TEXT NOT NULL,PRIMARY KEY(user_id,operation_id));
CREATE TABLE IF NOT EXISTS sync_settings(user_id TEXT PRIMARY KEY,enabled INTEGER NOT NULL,remote_user_id TEXT NOT NULL,cursor INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sync_inbox(user_id TEXT NOT NULL,entity_type TEXT NOT NULL,entity_id TEXT NOT NULL,remote TEXT NOT NULL,PRIMARY KEY(user_id,entity_type,entity_id));
CREATE TABLE IF NOT EXISTS sync_conflicts(user_id TEXT NOT NULL,entity_type TEXT NOT NULL,entity_id TEXT NOT NULL,remote TEXT NOT NULL,PRIMARY KEY(user_id,entity_type,entity_id));
CREATE INDEX IF NOT EXISTS sync_pull ON sync_entities(user_id,seq);
"""
