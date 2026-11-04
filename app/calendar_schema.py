"""Private calendar snapshots, review drafts and opt-in reminders."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS calendar_sources(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,name TEXT NOT NULL,timezone TEXT NOT NULL,
 version INTEGER NOT NULL DEFAULT 0,enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
 created_at DOUBLE PRECISION NOT NULL,UNIQUE(user_id,id)
);
CREATE TABLE IF NOT EXISTS calendar_events(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,source_id TEXT NOT NULL,
 start_at DOUBLE PRECISION NOT NULL,end_at DOUBLE PRECISION NOT NULL,title TEXT NOT NULL,
 fingerprint TEXT NOT NULL,CHECK(end_at>start_at),
 FOREIGN KEY(user_id,source_id) REFERENCES calendar_sources(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS calendar_events_window ON calendar_events(user_id,start_at,end_at);
CREATE INDEX IF NOT EXISTS calendar_events_source ON calendar_events(user_id,source_id,start_at);
CREATE TABLE IF NOT EXISTS calendar_imports(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,source_id TEXT NOT NULL,base_version INTEGER NOT NULL,
 starts_at DOUBLE PRECISION NOT NULL,ends_at DOUBLE PRECISION NOT NULL,mode TEXT NOT NULL,
 ciphertext TEXT NOT NULL,digest TEXT NOT NULL,expires_at DOUBLE PRECISION NOT NULL,status TEXT NOT NULL,
 FOREIGN KEY(user_id,source_id) REFERENCES calendar_sources(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS calendar_imports_owner ON calendar_imports(user_id,source_id,expires_at);
CREATE TABLE IF NOT EXISTS calendar_graph_state(
 user_id TEXT NOT NULL,source_id TEXT NOT NULL,ciphertext TEXT NOT NULL,
 PRIMARY KEY(user_id,source_id),
 FOREIGN KEY(user_id,source_id) REFERENCES calendar_sources(user_id,id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS calendar_graph_watch(
 user_id TEXT NOT NULL,source_id TEXT NOT NULL,enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
 ciphertext TEXT NOT NULL,version INTEGER NOT NULL,next_poll DOUBLE PRECISION NOT NULL,
 interval_minutes INTEGER NOT NULL CHECK(interval_minutes BETWEEN 15 AND 1440),
 last_success_at DOUBLE PRECISION NOT NULL,
 last_error TEXT,
 PRIMARY KEY(user_id,source_id),
 FOREIGN KEY(user_id,source_id) REFERENCES calendar_sources(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS calendar_graph_watch_due ON calendar_graph_watch(enabled,next_poll);
CREATE TABLE IF NOT EXISTS calendar_notifications(
 user_id TEXT PRIMARY KEY,enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
 source_id TEXT NOT NULL,channel_id TEXT NOT NULL,timezone TEXT NOT NULL,
 quiet_start TEXT,quiet_end TEXT,lead_minutes INTEGER NOT NULL CHECK(lead_minutes BETWEEN 5 AND 1440),
 notify_changes INTEGER NOT NULL DEFAULT 0 CHECK(notify_changes IN (0,1)),
 version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS calendar_change_outbox(
 user_id TEXT NOT NULL,source_id TEXT NOT NULL,calendar_version INTEGER NOT NULL,
 settings_version INTEGER NOT NULL,watch_version INTEGER NOT NULL,
 added INTEGER NOT NULL,updated INTEGER NOT NULL,removed INTEGER NOT NULL,
 created_at DOUBLE PRECISION NOT NULL,next_attempt DOUBLE PRECISION NOT NULL,
 PRIMARY KEY(user_id,source_id),
 FOREIGN KEY(user_id,source_id) REFERENCES calendar_sources(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS calendar_change_outbox_due ON calendar_change_outbox(next_attempt,user_id,source_id);
CREATE TABLE IF NOT EXISTS calendar_oauth_sessions(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,source_id TEXT NOT NULL,state_hash TEXT NOT NULL UNIQUE,
 ciphertext TEXT NOT NULL,status TEXT NOT NULL,expires_at DOUBLE PRECISION NOT NULL,
 source_version INTEGER NOT NULL,watch_version INTEGER NOT NULL,
 start_day TEXT NOT NULL,end_day TEXT NOT NULL,background INTEGER NOT NULL CHECK(background IN (0,1)),
 binding_source TEXT,binding_channel TEXT,result TEXT,
 FOREIGN KEY(user_id,source_id) REFERENCES calendar_sources(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS calendar_oauth_expiry ON calendar_oauth_sessions(expires_at);
CREATE INDEX IF NOT EXISTS calendar_oauth_owner ON calendar_oauth_sessions(user_id,source_id);
"""
