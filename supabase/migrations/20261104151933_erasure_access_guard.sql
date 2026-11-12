-- Keep existing owner reads until an erasure request, then deny them even if a
-- previously issued JWT is still valid. The helper accepts no user argument.
-- Its owner must be able to read account_erasure despite the backend-only RLS.
CREATE SCHEMA IF NOT EXISTS knowly_private;
REVOKE ALL ON SCHEMA knowly_private FROM PUBLIC, anon, authenticated;
GRANT USAGE ON SCHEMA knowly_private TO authenticated;

CREATE OR REPLACE FUNCTION knowly_private.account_active()
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog
AS $$
  SELECT (SELECT auth.uid()) IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM public.account_erasure AS e
    WHERE e.user_id = (SELECT auth.uid())::text
  )
$$;
REVOKE ALL ON FUNCTION knowly_private.account_active() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION knowly_private.account_active() TO authenticated;

DO $$
DECLARE target text;
BEGIN
  FOREACH target IN ARRAY ARRAY[
    'sources','messages','tasks','schedules','user_state','task_details',
    'schedule_details','message_details','plans','changes','documents','chunks',
    'attempts','conversations','proposals','source_options','usage_daily','knowledge_vectors'
  ] LOOP
    EXECUTE format('DROP POLICY IF EXISTS knowly_erasure_read_guard ON public.%I', target);
    EXECUTE format(
      'CREATE POLICY knowly_erasure_read_guard ON public.%I AS RESTRICTIVE FOR SELECT TO authenticated USING ((SELECT knowly_private.account_active()))',
      target
    );
  END LOOP;
END $$;

-- A restrictive policy affects only this bucket and cannot broaden existing
-- bucket-specific policies. Service-role backend access continues unchanged.
DROP POLICY IF EXISTS knowly_erasure_storage_guard ON storage.objects;
CREATE POLICY knowly_erasure_storage_guard ON storage.objects
  AS RESTRICTIVE FOR SELECT TO authenticated
  USING (bucket_id <> 'knowly-private' OR (SELECT knowly_private.account_active()));
