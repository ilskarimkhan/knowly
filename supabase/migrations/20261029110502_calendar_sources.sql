-- Backend-only calendar integration.

CREATE TABLE IF NOT EXISTS calendar_sources(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,name TEXT NOT NULL,timezone TEXT NOT NULL,
 version INTEGER NOT NULL DEFAULT 0,enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
 created_at DOUBLE PRECISION NOT NULL,UNIQUE(user_id,id)
);
CREATE TABLE IF NOT EXISTS calendar_events(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,source_id TEXT NOT NULL,
 start_at DOUBLE PRECISION NOT NULL,end_at DOUBLE PRECISION NOT NULL,title TEXT NOT NULL,
 fingerprint TEXT NOT NULL,CHECK(end_at>start_at),
 FOREIGN KEY(user_id,source_id) REFERENCES calendar_sources(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS calendar_events_window ON calendar_events(user_id,start_at,end_at);
CREATE INDEX IF NOT EXISTS calendar_events_source ON calendar_events(user_id,source_id,start_at);
CREATE TABLE IF NOT EXISTS calendar_imports(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,source_id TEXT NOT NULL,base_version INTEGER NOT NULL,
 starts_at DOUBLE PRECISION NOT NULL,ends_at DOUBLE PRECISION NOT NULL,mode TEXT NOT NULL,
 ciphertext TEXT NOT NULL,digest TEXT NOT NULL,expires_at DOUBLE PRECISION NOT NULL,status TEXT NOT NULL,
 FOREIGN KEY(user_id,source_id) REFERENCES calendar_sources(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS calendar_imports_owner ON calendar_imports(user_id,source_id,expires_at);
CREATE TABLE IF NOT EXISTS calendar_graph_state(
 user_id TEXT NOT NULL,source_id TEXT NOT NULL,ciphertext TEXT NOT NULL,
 PRIMARY KEY(user_id,source_id),
 FOREIGN KEY(user_id,source_id) REFERENCES calendar_sources(user_id,id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS calendar_graph_watch(
 user_id TEXT NOT NULL,source_id TEXT NOT NULL,enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
 ciphertext TEXT NOT NULL,version INTEGER NOT NULL,next_poll DOUBLE PRECISION NOT NULL,
 interval_minutes INTEGER NOT NULL CHECK(interval_minutes BETWEEN 15 AND 1440),
 last_success_at DOUBLE PRECISION NOT NULL,
 last_error TEXT,
 PRIMARY KEY(user_id,source_id),
 FOREIGN KEY(user_id,source_id) REFERENCES calendar_sources(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS calendar_graph_watch_due ON calendar_graph_watch(enabled,next_poll);
CREATE TABLE IF NOT EXISTS calendar_notifications(
 user_id TEXT PRIMARY KEY,enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
 source_id TEXT NOT NULL,channel_id TEXT NOT NULL,timezone TEXT NOT NULL,
 quiet_start TEXT,quiet_end TEXT,lead_minutes INTEGER NOT NULL CHECK(lead_minutes BETWEEN 5 AND 1440),
 notify_changes INTEGER NOT NULL DEFAULT 0 CHECK(notify_changes IN (0,1)),
 version INTEGER NOT NULL DEFAULT 1
);

DO $$ DECLARE target text; BEGIN
FOREACH target IN ARRAY ARRAY['calendar_sources','calendar_events','calendar_imports','calendar_graph_state','calendar_graph_watch','calendar_notifications'] LOOP
EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',target);
EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC,anon,authenticated',target);
IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=target AND policyname='knowly_backend_only') THEN
EXECUTE format('CREATE POLICY knowly_backend_only ON public.%I AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false)',target);
END IF;
END LOOP; END $$;
