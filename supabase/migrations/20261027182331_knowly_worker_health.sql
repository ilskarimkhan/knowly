
CREATE TABLE IF NOT EXISTS worker_heartbeats(
 deployment_id TEXT NOT NULL,instance_id TEXT NOT NULL,build_revision TEXT,
 started_at DOUBLE PRECISION NOT NULL,seen_at DOUBLE PRECISION NOT NULL,
 stopped INTEGER NOT NULL CHECK(stopped IN (0,1)),progress TEXT NOT NULL,
 PRIMARY KEY(deployment_id,instance_id)
);
CREATE INDEX IF NOT EXISTS worker_heartbeats_recent ON worker_heartbeats(deployment_id,seen_at DESC);

ALTER TABLE public.worker_heartbeats ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.worker_heartbeats FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='worker_heartbeats' AND policyname='knowly_backend_only') THEN
CREATE POLICY knowly_backend_only ON public.worker_heartbeats AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
END IF;
END $$;
