"""Private configuration only; no messages are stored or ingested."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS telegram_business_bindings(
 user_id TEXT NOT NULL,source_id TEXT NOT NULL,connection_hash TEXT NOT NULL,
 connection_cipher TEXT NOT NULL,rules_cipher TEXT NOT NULL,owner_chat_id TEXT NOT NULL,
 source_secret_hash TEXT NOT NULL,version INTEGER NOT NULL,revoked INTEGER NOT NULL DEFAULT 0,
 updated_at DOUBLE PRECISION NOT NULL,
 PRIMARY KEY(user_id,source_id),UNIQUE(source_id),
 FOREIGN KEY(user_id,source_id) REFERENCES sources(user_id,id) ON DELETE CASCADE
);
"""


CONSENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS telegram_business_collection_consent(
 user_id TEXT NOT NULL,source_id TEXT NOT NULL,binding_version INTEGER NOT NULL,
 consent_version INTEGER NOT NULL,policy_version INTEGER NOT NULL,
 granted_at DOUBLE PRECISION NOT NULL,expires_at DOUBLE PRECISION NOT NULL,
 retention_hours INTEGER NOT NULL,revoked INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(user_id,source_id),
 FOREIGN KEY(user_id,source_id) REFERENCES telegram_business_bindings(user_id,source_id) ON DELETE CASCADE,
 CHECK(consent_version>0),CHECK(binding_version>0),CHECK(policy_version>0),
 CHECK(retention_hours BETWEEN 1 AND 168),CHECK(expires_at>granted_at),CHECK(revoked IN (0,1))
);
"""

SCHEMA += CONSENT_SCHEMA
