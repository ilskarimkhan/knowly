"""Portable account-scoped source spans for reviewed assignments."""

SCHEMA = """
CREATE UNIQUE INDEX IF NOT EXISTS messages_tenant_id ON messages(user_id,id);
CREATE TABLE IF NOT EXISTS source_task_evidence(
 task_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,message_id TEXT NOT NULL,
 proposal_id TEXT,quote TEXT NOT NULL,corrected_fields TEXT NOT NULL,
 FOREIGN KEY(user_id,task_id) REFERENCES tasks(user_id,id) ON DELETE CASCADE,
 FOREIGN KEY(user_id,message_id) REFERENCES messages(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS source_task_evidence_message ON source_task_evidence(user_id,message_id);
"""
