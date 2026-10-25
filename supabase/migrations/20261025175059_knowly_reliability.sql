-- Additive review fixes. No inferred chronology for legacy conversations.

CREATE UNIQUE INDEX IF NOT EXISTS tasks_tenant_id ON tasks(user_id,id);
CREATE UNIQUE INDEX IF NOT EXISTS documents_tenant_id ON documents(user_id,id);
CREATE UNIQUE INDEX IF NOT EXISTS conversations_tenant_id ON conversations(user_id,id);
CREATE UNIQUE INDEX IF NOT EXISTS proposals_tenant_id ON proposals(user_id,id);
CREATE UNIQUE INDEX IF NOT EXISTS sources_tenant_id ON sources(user_id,id);
CREATE TABLE IF NOT EXISTS conversation_turns(
 conversation_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,request_text TEXT NOT NULL,
 created_at TEXT NOT NULL,turn_number INTEGER NOT NULL,
 UNIQUE(user_id,turn_number),
 FOREIGN KEY(user_id,conversation_id) REFERENCES conversations(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS conversation_turns_recent ON conversation_turns(user_id,turn_number DESC);
CREATE TABLE IF NOT EXISTS proposal_details(
 proposal_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,version INTEGER NOT NULL DEFAULT 0,
 applied_task_ids TEXT NOT NULL DEFAULT '[]',
 FOREIGN KEY(user_id,proposal_id) REFERENCES proposals(user_id,id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS task_evidence(
 task_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,document_id TEXT NOT NULL,proposal_id TEXT NOT NULL,
 quote TEXT NOT NULL,locator TEXT NOT NULL,corrected_fields TEXT NOT NULL,
 FOREIGN KEY(user_id,task_id) REFERENCES tasks(user_id,id) ON DELETE CASCADE,
 FOREIGN KEY(user_id,document_id) REFERENCES documents(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS task_evidence_document ON task_evidence(user_id,document_id);
-- Minimal lineage survives deletion of the source/quote, preventing derived
-- task text from silently becoming eligible for cloud AI after source deletion.
CREATE TABLE IF NOT EXISTS task_lineage(
 task_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,document_id TEXT NOT NULL,
 FOREIGN KEY(user_id,task_id) REFERENCES tasks(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS task_lineage_document ON task_lineage(user_id,document_id);
CREATE TABLE IF NOT EXISTS telegram_edits(
 user_id TEXT NOT NULL,source_id TEXT NOT NULL,channel_id TEXT NOT NULL,
 proposal_id TEXT NOT NULL,action_index INTEGER NOT NULL,field TEXT NOT NULL,
 version INTEGER NOT NULL,expires_at DOUBLE PRECISION NOT NULL,
 PRIMARY KEY(user_id,source_id,channel_id),
 FOREIGN KEY(user_id,proposal_id) REFERENCES proposals(user_id,id) ON DELETE CASCADE,
 FOREIGN KEY(user_id,source_id) REFERENCES sources(user_id,id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS quota_counters(
 bucket TEXT NOT NULL,subject TEXT NOT NULL,window_start INTEGER NOT NULL,used INTEGER NOT NULL,
 PRIMARY KEY(bucket,subject,window_start)
);
CREATE INDEX IF NOT EXISTS quota_expiry ON quota_counters(window_start);
CREATE TABLE IF NOT EXISTS ai_usage(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,provider TEXT NOT NULL,model TEXT NOT NULL,
 purpose TEXT NOT NULL,started_at TEXT NOT NULL,status TEXT NOT NULL,
 reserved_tokens INTEGER NOT NULL,input_tokens INTEGER,output_tokens INTEGER,cost_usd DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS ai_usage_owner ON ai_usage(user_id,started_at);
CREATE TABLE IF NOT EXISTS document_sizes(
 document_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,bytes INTEGER NOT NULL,
 FOREIGN KEY(user_id,document_id) REFERENCES documents(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS document_sizes_owner ON document_sizes(user_id);
INSERT INTO document_sizes SELECT id,user_id,10485760 FROM documents WHERE true ON CONFLICT(document_id) DO NOTHING;
CREATE INDEX IF NOT EXISTS jobs_owner_status ON jobs(user_id,status);
CREATE TABLE IF NOT EXISTS account_erasure(
 user_id TEXT PRIMARY KEY,status TEXT NOT NULL,requested_at TEXT NOT NULL,completed_at TEXT
);
CREATE TABLE IF NOT EXISTS review_versions(name TEXT PRIMARY KEY);
UPDATE plans SET base_revision=-1 WHERE NOT EXISTS(SELECT 1 FROM review_versions WHERE name='sessions-v1');
INSERT INTO review_versions VALUES('sessions-v1') ON CONFLICT(name) DO NOTHING;

DO $$ DECLARE target text; BEGIN
FOREACH target IN ARRAY ARRAY['conversation_turns','proposal_details','task_evidence','task_lineage','telegram_edits','quota_counters','ai_usage','document_sizes','account_erasure','review_versions'] LOOP
EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',target);
EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC,anon,authenticated',target);
IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=target AND policyname='knowly_backend_only') THEN
EXECUTE format('CREATE POLICY knowly_backend_only ON public.%I AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false)',target);
END IF; END LOOP; END $$;
