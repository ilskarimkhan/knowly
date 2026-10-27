-- Additive source evidence and extraction progress.

CREATE UNIQUE INDEX IF NOT EXISTS messages_tenant_id ON messages(user_id,id);
CREATE TABLE IF NOT EXISTS source_task_evidence(
 task_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,message_id TEXT NOT NULL,
 proposal_id TEXT,quote TEXT NOT NULL,corrected_fields TEXT NOT NULL,
 FOREIGN KEY(user_id,task_id) REFERENCES tasks(user_id,id) ON DELETE CASCADE,
 FOREIGN KEY(user_id,message_id) REFERENCES messages(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS source_task_evidence_message ON source_task_evidence(user_id,message_id);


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

DO $$ DECLARE target text; BEGIN
FOREACH target IN ARRAY ARRAY['source_task_evidence','extraction_sessions','extraction_spans','extraction_receipts'] LOOP
EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',target);
EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC,anon,authenticated',target);
IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=target AND policyname='knowly_backend_only') THEN
EXECUTE format('CREATE POLICY knowly_backend_only ON public.%I AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false)',target);
END IF; END LOOP; END $$;
