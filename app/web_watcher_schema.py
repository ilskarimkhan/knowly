"""app/web_watcher_schema.py - Database Schema for Web Watcher (Phase 5).

Stores autonomous web observation targets and detected change history.
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS web_watcher_targets(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  url TEXT NOT NULL,
  title TEXT NOT NULL,
  selector TEXT NOT NULL DEFAULT '',
  interval_hours INTEGER NOT NULL DEFAULT 24,
  last_checked_at TEXT,
  last_hash TEXT,
  last_snapshot_text TEXT,
  last_snapshot_html TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  last_change_detected_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS web_watcher_targets_owner ON web_watcher_targets(user_id, status);
CREATE INDEX IF NOT EXISTS web_watcher_targets_active ON web_watcher_targets(status, interval_hours);

CREATE TABLE IF NOT EXISTS web_watcher_changes(
  id TEXT PRIMARY KEY,
  target_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  detected_at TEXT NOT NULL,
  previous_hash TEXT NOT NULL,
  new_hash TEXT NOT NULL,
  diff_summary TEXT NOT NULL,
  diff_additions TEXT NOT NULL,
  diff_deletions TEXT NOT NULL,
  screenshot_path TEXT,
  notified_in_telegram INTEGER NOT NULL DEFAULT 0,
  FOREIGN KEY(target_id) REFERENCES web_watcher_targets(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS web_watcher_changes_target ON web_watcher_changes(target_id, detected_at);
CREATE INDEX IF NOT EXISTS web_watcher_changes_user ON web_watcher_changes(user_id, detected_at);
"""
