"""Portable private extraction ledger; PostgreSQL migrations apply RLS separately."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS extraction_sessions(
 user_id TEXT NOT NULL,document_id TEXT NOT NULL,digest TEXT NOT NULL,
 total_chars INTEGER NOT NULL,created_at DOUBLE PRECISION NOT NULL,
 PRIMARY KEY(user_id,document_id),
 FOREIGN KEY(user_id,document_id) REFERENCES documents(user_id,id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS extraction_spans(
 user_id TEXT NOT NULL,document_id TEXT NOT NULL,digest TEXT NOT NULL,
 start_offset INTEGER NOT NULL,end_offset INTEGER NOT NULL,status TEXT NOT NULL,
 lease_token TEXT,lease_until DOUBLE PRECISION,request_id TEXT,
 PRIMARY KEY(user_id,document_id,digest,start_offset,end_offset),
 FOREIGN KEY(user_id,document_id) REFERENCES extraction_sessions(user_id,document_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS extraction_spans_work ON extraction_spans(user_id,document_id,digest,status,start_offset);
CREATE TABLE IF NOT EXISTS extraction_receipts(
 user_id TEXT NOT NULL,document_id TEXT NOT NULL,digest TEXT NOT NULL,request_id TEXT NOT NULL,
 outcome TEXT NOT NULL,start_offset INTEGER NOT NULL,end_offset INTEGER NOT NULL,
 lease_token TEXT,proposal_id TEXT,request_fingerprint TEXT NOT NULL,
 PRIMARY KEY(user_id,document_id,request_id),
 FOREIGN KEY(user_id,document_id) REFERENCES extraction_sessions(user_id,document_id) ON DELETE CASCADE
);
"""
