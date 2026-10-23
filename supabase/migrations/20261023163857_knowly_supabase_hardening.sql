-- Managed Supabase deployment: close default privileges, isolate pgvector,
-- document backend-only tables and cover tenant foreign-key lookups.
CREATE SCHEMA IF NOT EXISTS extensions;
DO $$ BEGIN
  IF EXISTS (
    SELECT 1 FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace
    WHERE e.extname='vector' AND n.nspname <> 'extensions'
  ) THEN
    ALTER EXTENSION vector SET SCHEMA extensions;
  END IF;
END $$;
GRANT USAGE ON SCHEMA extensions TO authenticated;

CREATE TABLE IF NOT EXISTS public.knowly_migrations(name text PRIMARY KEY);
ALTER TABLE public.knowly_migrations ENABLE ROW LEVEL SECURITY;

REVOKE CREATE ON SCHEMA public FROM PUBLIC, anon, authenticated;
ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM anon, authenticated;
ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM anon, authenticated;
ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC, anon, authenticated;

DO $$
DECLARE target text;
BEGIN
  FOREACH target IN ARRAY ARRAY[
    'sources','messages','tasks','schedules','user_state','task_details',
    'schedule_details','message_details','plans','changes','documents','chunks',
    'attempts','conversations','proposals','source_options','usage_daily','knowledge_vectors'
  ] LOOP
    EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC',target);
    EXECUTE format(
      'ALTER POLICY %I ON public.%I TO authenticated USING (user_id = (SELECT auth.uid())::text)',
      target || '_owner_read', target
    );
  END LOOP;
  -- These tables are deliberately API/worker-only. A restrictive policy keeps
  -- browser roles denied even if a future permissive policy is added by mistake.
  FOREACH target IN ARRAY ARRAY[
    'users','jobs','resources','source_secrets','link_codes','bot_routes','subscriptions',
    'runtime_preferences','cloud_grants','document_policy','local_vectors',
    'sync_entities','sync_outbox','sync_receipts','sync_settings','sync_inbox','sync_conflicts',
    'knowly_migrations'
  ] LOOP
    EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC,anon,authenticated',target);
    IF NOT EXISTS (
      SELECT 1 FROM pg_policies WHERE schemaname='public'
        AND tablename=target AND policyname='knowly_backend_only'
    ) THEN
      EXECUTE format(
        'CREATE POLICY knowly_backend_only ON public.%I AS RESTRICTIVE FOR ALL TO anon,authenticated USING (false) WITH CHECK (false)',
        target
      );
    END IF;
  END LOOP;
END $$;

ALTER POLICY knowly_private_read ON storage.objects TO authenticated
  USING(bucket_id='knowly-private' AND (storage.foldername(name))[1]=(SELECT auth.uid())::text);
UPDATE storage.buckets
SET public=false, file_size_limit=10485760,
    allowed_mime_types=ARRAY[
      'application/pdf','text/plain','image/png','image/jpeg',
      'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
      'application/vnd.openxmlformats-officedocument.presentationml.presentation',
      'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    ]
WHERE id='knowly-private';

-- Match all columns of the foreign keys, with user_id first for tenant scans.
CREATE INDEX IF NOT EXISTS messages_source_lookup ON public.messages(user_id,source_id);
CREATE INDEX IF NOT EXISTS task_details_owner_lookup ON public.task_details(user_id,task_id);
CREATE INDEX IF NOT EXISTS message_details_owner_lookup ON public.message_details(user_id,message_id);
CREATE INDEX IF NOT EXISTS attempts_resource_lookup ON public.attempts(user_id,resource_id);
CREATE INDEX IF NOT EXISTS source_secrets_owner_lookup ON public.source_secrets(user_id,source_id);
CREATE INDEX IF NOT EXISTS source_options_owner_lookup ON public.source_options(user_id,source_id);
CREATE INDEX IF NOT EXISTS document_policy_owner_lookup ON public.document_policy(user_id,document_id);
CREATE INDEX IF NOT EXISTS proposals_owner_lookup ON public.proposals(user_id);
CREATE INDEX IF NOT EXISTS link_codes_owner_lookup ON public.link_codes(user_id,platform);
CREATE INDEX IF NOT EXISTS subscriptions_owner_lookup ON public.subscriptions(user_id,source_id);
CREATE INDEX IF NOT EXISTS subscriptions_expiry_lookup ON public.subscriptions(expires_at);
CREATE INDEX IF NOT EXISTS bot_routes_owner_lookup ON public.bot_routes(user_id,source_id);

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='bot_routes_source_owner' AND conrelid='public.bot_routes'::regclass) THEN
    ALTER TABLE public.bot_routes ADD CONSTRAINT bot_routes_source_owner
      FOREIGN KEY(user_id,source_id) REFERENCES public.sources(user_id,id) ON DELETE CASCADE;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='subscriptions_source_owner' AND conrelid='public.subscriptions'::regclass) THEN
    ALTER TABLE public.subscriptions ADD CONSTRAINT subscriptions_source_owner
      FOREIGN KEY(user_id,source_id) REFERENCES public.sources(user_id,id) ON DELETE CASCADE;
  END IF;
END $$;

SELECT pg_notify('pgrst','reload schema');
