"""Durable SQL schema for per-chat access permissions, isolated context, and reply drafts."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_permissions(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  source_id TEXT NOT NULL DEFAULT '',
  platform TEXT NOT NULL DEFAULT 'telegram',
  chat_id TEXT NOT NULL,
  chat_title TEXT NOT NULL DEFAULT '',
  chat_type TEXT NOT NULL DEFAULT 'group',
  chat_mode TEXT NOT NULL DEFAULT 'off' CHECK(chat_mode IN ('off','read_only','draft_approve','auto_reply')),
  reply_scope TEXT NOT NULL DEFAULT 'schedule_and_tasks',
  max_replies_per_hour INTEGER NOT NULL DEFAULT 3 CHECK(max_replies_per_hour BETWEEN 0 AND 60),
  allow_public_notes INTEGER NOT NULL DEFAULT 0 CHECK(allow_public_notes IN (0,1)),
  owner_chat_id TEXT NOT NULL DEFAULT '',
  last_auto_reply_at DOUBLE PRECISION,
  discovered_notified INTEGER NOT NULL DEFAULT 0 CHECK(discovered_notified IN (0,1)),
  created_at DOUBLE PRECISION NOT NULL,
  updated_at DOUBLE PRECISION NOT NULL,
  UNIQUE(user_id, platform, chat_id)
);
CREATE INDEX IF NOT EXISTS chat_permissions_owner ON chat_permissions(user_id, platform, updated_at);
CREATE INDEX IF NOT EXISTS chat_permissions_lookup ON chat_permissions(platform, chat_id);

CREATE TABLE IF NOT EXISTS chat_context_messages(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  source_id TEXT NOT NULL DEFAULT '',
  platform TEXT NOT NULL DEFAULT 'telegram',
  chat_id TEXT NOT NULL,
  external_message_id TEXT NOT NULL DEFAULT '',
  sender_name TEXT NOT NULL DEFAULT '',
  sender_id TEXT NOT NULL DEFAULT '',
  text TEXT NOT NULL,
  origin_id TEXT NOT NULL DEFAULT '',
  created_at DOUBLE PRECISION NOT NULL,
  UNIQUE(user_id, platform, chat_id, external_message_id)
);
CREATE INDEX IF NOT EXISTS chat_context_messages_chat ON chat_context_messages(user_id, platform, chat_id, created_at);

CREATE TABLE IF NOT EXISTS chat_reply_drafts(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  platform TEXT NOT NULL DEFAULT 'telegram',
  chat_id TEXT NOT NULL,
  chat_title TEXT NOT NULL DEFAULT '',
  trigger_message_id TEXT NOT NULL DEFAULT '',
  trigger_sender TEXT NOT NULL DEFAULT '',
  trigger_text TEXT NOT NULL DEFAULT '',
  draft_text TEXT NOT NULL,
  mode TEXT NOT NULL CHECK(mode IN ('draft_approve','auto_reply')),
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','editing','sent','rejected','blocked')),
  confidence DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  owner_chat_id TEXT NOT NULL DEFAULT '',
  context_origin_ids TEXT NOT NULL DEFAULT '[]',
  created_at DOUBLE PRECISION NOT NULL,
  updated_at DOUBLE PRECISION NOT NULL,
  sent_at DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS chat_reply_drafts_owner ON chat_reply_drafts(user_id, status, created_at);
CREATE INDEX IF NOT EXISTS chat_reply_drafts_rate ON chat_reply_drafts(user_id, platform, chat_id, status, sent_at);

CREATE TABLE IF NOT EXISTS chat_public_notes(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  platform TEXT NOT NULL DEFAULT 'telegram',
  chat_id TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL,
  content TEXT NOT NULL,
  document_id TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
  created_at DOUBLE PRECISION NOT NULL,
  updated_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS chat_public_notes_owner ON chat_public_notes(user_id, platform, chat_id, enabled, updated_at);

CREATE TABLE IF NOT EXISTS pilot_funnel_counters(
  user_id TEXT NOT NULL,
  metric_key TEXT NOT NULL,
  count INTEGER NOT NULL DEFAULT 0,
  updated_at DOUBLE PRECISION NOT NULL,
  PRIMARY KEY(user_id, metric_key)
);
"""
