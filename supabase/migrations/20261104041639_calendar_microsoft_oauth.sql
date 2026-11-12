-- Short-lived server-side OAuth state; encrypted credentials, never client accessible.
CREATE TABLE IF NOT EXISTS calendar_oauth_sessions(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,source_id TEXT NOT NULL,state_hash TEXT NOT NULL UNIQUE,
 ciphertext TEXT NOT NULL,status TEXT NOT NULL,expires_at DOUBLE PRECISION NOT NULL,
 source_version INTEGER NOT NULL,watch_version INTEGER NOT NULL,
 start_day TEXT NOT NULL,end_day TEXT NOT NULL,background INTEGER NOT NULL CHECK(background IN (0,1)),
 binding_source TEXT,binding_channel TEXT,result TEXT,
 FOREIGN KEY(user_id,source_id) REFERENCES calendar_sources(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS calendar_oauth_expiry ON calendar_oauth_sessions(expires_at);
CREATE INDEX IF NOT EXISTS calendar_oauth_owner ON calendar_oauth_sessions(user_id,source_id);
ALTER TABLE public.calendar_oauth_sessions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.calendar_oauth_sessions FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='calendar_oauth_sessions' AND policyname='knowly_backend_only') THEN
  CREATE POLICY knowly_backend_only ON public.calendar_oauth_sessions AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
 END IF;
END $$;
