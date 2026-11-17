"""app/auth_hub_schema.py - Database schema for Auth Hub (Phase 4).

Stores encrypted external OAuth 2.0 PKCE accounts (Google, Notion, GitHub)
and short-lived PKCE exchange sessions. Tokens are encrypted at rest with AES-GCM (Fernet)
and are NEVER exposed in plain text or in Telegram chat transcripts.
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS auth_hub_accounts(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  account_label TEXT,
  ciphertext TEXT NOT NULL,
  scopes TEXT NOT NULL,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(user_id, provider)
);
CREATE INDEX IF NOT EXISTS auth_hub_accounts_owner ON auth_hub_accounts(user_id, provider);

CREATE TABLE IF NOT EXISTS auth_hub_sessions(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  state_hash TEXT NOT NULL UNIQUE,
  verifier_ciphertext TEXT NOT NULL,
  redirect_uri TEXT NOT NULL,
  scopes TEXT NOT NULL,
  created_at DOUBLE PRECISION NOT NULL,
  expires_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS auth_hub_sessions_expiry ON auth_hub_sessions(expires_at);
CREATE INDEX IF NOT EXISTS auth_hub_sessions_owner ON auth_hub_sessions(user_id, provider);
"""
