"""Backend-only operational signals; never user content or credentials."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS worker_heartbeats(
 deployment_id TEXT NOT NULL,instance_id TEXT NOT NULL,build_revision TEXT,
 started_at DOUBLE PRECISION NOT NULL,seen_at DOUBLE PRECISION NOT NULL,
 stopped INTEGER NOT NULL CHECK(stopped IN (0,1)),progress TEXT NOT NULL,
 PRIMARY KEY(deployment_id,instance_id)
);
CREATE INDEX IF NOT EXISTS worker_heartbeats_recent ON worker_heartbeats(deployment_id,seen_at DESC);
"""
