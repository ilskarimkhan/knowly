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
"""
