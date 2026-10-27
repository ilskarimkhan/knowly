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

SCHEDULING_SCHEMA = """
CREATE TABLE IF NOT EXISTS queue_turns(
 user_id TEXT NOT NULL,lane TEXT NOT NULL,last_served DOUBLE PRECISION NOT NULL,
 PRIMARY KEY(user_id,lane)
);
CREATE INDEX IF NOT EXISTS queue_turns_lane ON queue_turns(lane,last_served);
CREATE TABLE IF NOT EXISTS outbound_limits(
 scope TEXT PRIMARY KEY,user_id TEXT NOT NULL,tokens DOUBLE PRECISION NOT NULL,
 updated_at DOUBLE PRECISION NOT NULL,blocked_until DOUBLE PRECISION NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS outbound_limits_owner ON outbound_limits(user_id);
CREATE INDEX IF NOT EXISTS outbound_limits_expiry ON outbound_limits(updated_at);
"""
SCHEMA += SCHEDULING_SCHEMA
