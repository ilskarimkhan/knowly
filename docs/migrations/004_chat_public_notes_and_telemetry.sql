-- Durable backend-only tables for per-chat public study notes and zero-PII pilot funnel counters.
CREATE TABLE IF NOT EXISTS public.chat_public_notes(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  platform TEXT NOT NULL DEFAULT 'telegram',
  chat_id TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL,
  content TEXT NOT NULL,
  document_id TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
  created_at DOUBLE PRECISION NOT NULL,
  updated_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS chat_public_notes_owner ON public.chat_public_notes(user_id, platform, chat_id, enabled, updated_at);
ALTER TABLE public.chat_public_notes ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.chat_public_notes FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='chat_public_notes' AND policyname='knowly_backend_only') THEN
    CREATE POLICY knowly_backend_only ON public.chat_public_notes AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.pilot_funnel_counters(
  user_id TEXT NOT NULL,
  metric_key TEXT NOT NULL,
  count INTEGER NOT NULL DEFAULT 0,
  updated_at DOUBLE PRECISION NOT NULL,
  PRIMARY KEY(user_id, metric_key)
);
ALTER TABLE public.pilot_funnel_counters ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.pilot_funnel_counters FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='pilot_funnel_counters' AND policyname='knowly_backend_only') THEN
    CREATE POLICY knowly_backend_only ON public.pilot_funnel_counters AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
  END IF;
END $$;
