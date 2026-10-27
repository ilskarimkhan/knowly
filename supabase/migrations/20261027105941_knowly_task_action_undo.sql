-- Bounded task actions and safe undo; backend only.

CREATE TABLE IF NOT EXISTS task_action_receipts(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,task_id TEXT NOT NULL,
 request_id TEXT NOT NULL,fingerprint TEXT NOT NULL,kind TEXT NOT NULL,
 before_state TEXT NOT NULL,after_state TEXT NOT NULL,after_guard TEXT NOT NULL,
 after_revision INTEGER NOT NULL,undone_revision INTEGER,changed INTEGER NOT NULL,
 created_at TEXT NOT NULL,
 UNIQUE(user_id,request_id),
 FOREIGN KEY(user_id,task_id) REFERENCES tasks(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS task_action_latest ON task_action_receipts(user_id,after_revision DESC);

ALTER TABLE public.task_action_receipts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.task_action_receipts FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='task_action_receipts' AND policyname='knowly_backend_only') THEN
CREATE POLICY knowly_backend_only ON public.task_action_receipts AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
END IF; END $$;
