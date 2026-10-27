"""Private, durable receipts for bounded task status and postpone undo."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS task_action_receipts(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,task_id TEXT NOT NULL,
 request_id TEXT NOT NULL,fingerprint TEXT NOT NULL,kind TEXT NOT NULL,
 before_state TEXT NOT NULL,after_state TEXT NOT NULL,after_guard TEXT NOT NULL,
 after_revision INTEGER NOT NULL,undone_revision INTEGER,changed INTEGER NOT NULL,
 created_at TEXT NOT NULL,
 UNIQUE(user_id,request_id),
 FOREIGN KEY(user_id,task_id) REFERENCES tasks(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS task_action_latest ON task_action_receipts(user_id,after_revision DESC);
"""
