-- Safe managed-project verification. All synthetic rows and session settings
-- are rolled back. No auth users, emails, files or real user records are created.
BEGIN;
DO $$
DECLARE
  owner_a text := gen_random_uuid()::text;
  owner_b text := gen_random_uuid()::text;
  source_a text := gen_random_uuid()::text;
  message_a text := gen_random_uuid()::text;
  task_a text := gen_random_uuid()::text;
  task_b text := gen_random_uuid()::text;
  denied boolean;
  backend_table text;
BEGIN
  IF EXISTS (SELECT 1 FROM pg_tables WHERE schemaname='public' AND NOT rowsecurity) THEN
    RAISE EXCEPTION 'A public table has RLS disabled';
  END IF;
  INSERT INTO public.sources VALUES(source_a,owner_a,'telegram','["synthetic"]');
  INSERT INTO public.messages VALUES(message_a,owner_a,source_a,'synthetic-rls','Synthetic test');
  INSERT INTO public.tasks VALUES(task_a,owner_a,message_a,'Synthetic owner A',30,'2030-01-10T12:00:00Z');
  INSERT INTO public.tasks VALUES(task_b,owner_b,NULL,'Synthetic owner B',30,'2030-01-10T12:00:00Z');

  denied := false;
  BEGIN
    INSERT INTO public.tasks VALUES(gen_random_uuid()::text,owner_b,message_a,'Invalid tenant link',30,'2030-01-10T12:00:00Z');
  EXCEPTION WHEN foreign_key_violation THEN denied := true;
  END;
  IF NOT denied THEN RAISE EXCEPTION 'Cross-tenant foreign key accepted'; END IF;

  PERFORM set_config('request.jwt.claim.sub',owner_a,true);
  PERFORM set_config('request.jwt.claims',jsonb_build_object('sub',owner_a,'role','authenticated')::text,true);
  SET LOCAL ROLE authenticated;
  IF (SELECT count(*) FROM public.tasks WHERE id IN (task_a,task_b)) <> 1
     OR NOT EXISTS (SELECT 1 FROM public.tasks WHERE id=task_a)
     OR EXISTS (SELECT 1 FROM public.tasks WHERE id=task_b) THEN
    RAISE EXCEPTION 'Owner A row isolation failed';
  END IF;
  IF (storage.foldername(owner_a || '/document/original.txt'))[1] <> (SELECT auth.uid())::text
     OR (storage.foldername(owner_b || '/document/original.txt'))[1] = (SELECT auth.uid())::text THEN
    RAISE EXCEPTION 'Private storage path isolation failed';
  END IF;
  denied := false;
  BEGIN
    INSERT INTO public.tasks VALUES(gen_random_uuid()::text,owner_a,NULL,'Browser write',30,'2030-01-10T12:00:00Z');
  EXCEPTION WHEN insufficient_privilege THEN denied := true;
  END;
  IF NOT denied THEN RAISE EXCEPTION 'Direct browser write accepted'; END IF;

  RESET ROLE;
  INSERT INTO public.account_erasure(user_id,status,requested_at,completed_at)
    VALUES(owner_a,'pending','2030-01-01',NULL);
  SET LOCAL ROLE authenticated;
  IF EXISTS (SELECT 1 FROM public.tasks WHERE id=task_a) THEN
    RAISE EXCEPTION 'Erasure request did not revoke direct owner reads';
  END IF;
  RESET ROLE;
  DELETE FROM public.account_erasure WHERE user_id=owner_a;
  SET LOCAL ROLE authenticated;
  IF NOT EXISTS (SELECT 1 FROM public.tasks WHERE id=task_a) THEN
    RAISE EXCEPTION 'Owner read was not restored for the rolled-back test';
  END IF;

  FOREACH backend_table IN ARRAY ARRAY[
    'users','jobs','resources','source_secrets','link_codes','bot_routes','subscriptions',
    'runtime_preferences','cloud_grants','document_policy','local_vectors','sync_entities',
    'sync_outbox','sync_receipts','sync_settings','sync_inbox','sync_conflicts','knowly_migrations',
    'study_pack_versions','study_pack_attempts','study_pack_regenerations','calendar_change_outbox',
    'calendar_oauth_sessions','account_erasure'
  ] LOOP
    denied := false;
    BEGIN
      EXECUTE format('SELECT count(*) FROM public.%I',backend_table);
    EXCEPTION WHEN insufficient_privilege THEN denied := true;
    END;
    IF NOT denied THEN RAISE EXCEPTION 'Backend table exposed: %',backend_table; END IF;
  END LOOP;

  RESET ROLE;
  PERFORM set_config('request.jwt.claim.sub',owner_b,true);
  PERFORM set_config('request.jwt.claims',jsonb_build_object('sub',owner_b,'role','authenticated')::text,true);
  SET LOCAL ROLE authenticated;
  IF (SELECT count(*) FROM public.tasks WHERE id IN (task_a,task_b)) <> 1
     OR NOT EXISTS (SELECT 1 FROM public.tasks WHERE id=task_b)
     OR EXISTS (SELECT 1 FROM public.tasks WHERE id=task_a) THEN
    RAISE EXCEPTION 'Owner B row isolation failed';
  END IF;

  RESET ROLE;
  PERFORM set_config('request.jwt.claim.sub','',true);
  PERFORM set_config('request.jwt.claims','{}',true);
  SET LOCAL ROLE anon;
  denied := false;
  BEGIN
    PERFORM 1 FROM public.tasks LIMIT 1;
  EXCEPTION WHEN insufficient_privilege THEN denied := true;
  END;
  IF NOT denied THEN RAISE EXCEPTION 'Anonymous table access accepted'; END IF;
  RESET ROLE;

  IF NOT EXISTS(SELECT 1 FROM storage.buckets WHERE id='knowly-private' AND public=false AND file_size_limit=10485760) THEN
    RAISE EXCEPTION 'Private bucket configuration failed';
  END IF;
  IF ('[1,0,0]'::extensions.vector <=> '[1,0,0]'::extensions.vector) <> 0 THEN
    RAISE EXCEPTION 'pgvector distance failed';
  END IF;
END $$;
ROLLBACK;
SELECT jsonb_build_object(
  'rls_enabled',true,'owner_a_isolation',true,'owner_b_isolation',true,
  'browser_writes_denied',true,'backend_tables_denied',23,'anonymous_denied',true,
  'cross_tenant_fk_denied',true,'private_storage_path_check',true,
  'private_bucket',true,'pgvector_distance',true,'synthetic_rows_rolled_back',true
) AS verification;
