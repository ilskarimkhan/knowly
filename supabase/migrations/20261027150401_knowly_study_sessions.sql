-- Manual study records and authoritative device progress; backend only.

CREATE TABLE IF NOT EXISTS study_sessions(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,task_id TEXT NOT NULL,
 request_id TEXT NOT NULL,fingerprint TEXT NOT NULL,
 minutes INTEGER NOT NULL CHECK(minutes>=1 AND minutes<=480),
 credited_minutes INTEGER NOT NULL CHECK(credited_minutes>=0 AND credited_minutes<=minutes),
 recorded_revision INTEGER NOT NULL,voided_revision INTEGER,created_at TEXT NOT NULL,
 UNIQUE(user_id,request_id),
 FOREIGN KEY(user_id,task_id) REFERENCES tasks(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS study_sessions_task ON study_sessions(user_id,task_id,recorded_revision DESC,id DESC);
CREATE TABLE IF NOT EXISTS device_task_progress(
 user_id TEXT NOT NULL,task_id TEXT NOT NULL,
 studied_minutes INTEGER NOT NULL CHECK(studied_minutes>=0),
 credited_minutes INTEGER NOT NULL CHECK(credited_minutes>=0),
 seq INTEGER NOT NULL CHECK(seq>=0),PRIMARY KEY(user_id,task_id),
 FOREIGN KEY(user_id,task_id) REFERENCES tasks(user_id,id) ON DELETE CASCADE
);

DO $$ DECLARE target text; BEGIN
FOREACH target IN ARRAY ARRAY['study_sessions','device_task_progress'] LOOP
EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',target);
EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC,anon,authenticated',target);
IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=target AND policyname='knowly_backend_only') THEN
EXECUTE format('CREATE POLICY knowly_backend_only ON public.%I AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false)',target);
END IF;
END LOOP; END $$;
