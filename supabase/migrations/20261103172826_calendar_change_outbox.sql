-- Durable, content-free change notices; accessible to the backend only.
CREATE TABLE IF NOT EXISTS calendar_change_outbox(
 user_id TEXT NOT NULL,source_id TEXT NOT NULL,calendar_version INTEGER NOT NULL,
 settings_version INTEGER NOT NULL,watch_version INTEGER NOT NULL,
 added INTEGER NOT NULL,updated INTEGER NOT NULL,removed INTEGER NOT NULL,
 created_at DOUBLE PRECISION NOT NULL,next_attempt DOUBLE PRECISION NOT NULL,
 PRIMARY KEY(user_id,source_id),
 FOREIGN KEY(user_id,source_id) REFERENCES calendar_sources(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS calendar_change_outbox_due ON calendar_change_outbox(next_attempt,user_id,source_id);
ALTER TABLE public.calendar_change_outbox ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.calendar_change_outbox FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='calendar_change_outbox' AND policyname='knowly_backend_only') THEN
  CREATE POLICY knowly_backend_only ON public.calendar_change_outbox AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
 END IF;
END $$;
