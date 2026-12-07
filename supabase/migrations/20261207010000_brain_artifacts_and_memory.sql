-- Durable backend-only tables for user memory facts, versioned study artifacts, and media asset cache.
CREATE TABLE IF NOT EXISTS public.user_memory_facts(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  fact_key TEXT NOT NULL,
  fact_value TEXT NOT NULL,
  category TEXT NOT NULL DEFAULT 'profile',
  updated_at DOUBLE PRECISION NOT NULL,
  UNIQUE(user_id, fact_key)
);
CREATE INDEX IF NOT EXISTS user_memory_facts_owner ON public.user_memory_facts(user_id, updated_at);
ALTER TABLE public.user_memory_facts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.user_memory_facts FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='user_memory_facts' AND policyname='knowly_backend_only') THEN
    CREATE POLICY knowly_backend_only ON public.user_memory_facts AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.media_asset_cache(
  cache_key TEXT PRIMARY KEY,
  media_type TEXT NOT NULL,
  query TEXT NOT NULL,
  source_name TEXT NOT NULL,
  source_url TEXT NOT NULL,
  attribution TEXT NOT NULL,
  metadata_json TEXT NOT NULL,
  local_path TEXT NOT NULL DEFAULT '',
  content_hash TEXT NOT NULL DEFAULT '',
  created_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS media_asset_cache_created ON public.media_asset_cache(media_type, created_at);
ALTER TABLE public.media_asset_cache ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.media_asset_cache FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='media_asset_cache' AND policyname='knowly_backend_only') THEN
    CREATE POLICY knowly_backend_only ON public.media_asset_cache AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.artifacts(
  artifact_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  artifact_type TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  root_prompt TEXT NOT NULL DEFAULT '',
  current_version INTEGER NOT NULL DEFAULT 1,
  current_version_id TEXT NOT NULL DEFAULT '',
  created_at DOUBLE PRECISION NOT NULL,
  updated_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS artifacts_owner ON public.artifacts(user_id, updated_at);
CREATE INDEX IF NOT EXISTS artifacts_owner_type ON public.artifacts(user_id, artifact_type, updated_at);
ALTER TABLE public.artifacts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.artifacts FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='artifacts' AND policyname='knowly_backend_only') THEN
    CREATE POLICY knowly_backend_only ON public.artifacts AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.artifact_versions(
  version_id TEXT PRIMARY KEY,
  artifact_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  version_num INTEGER NOT NULL,
  parent_version_id TEXT NOT NULL DEFAULT '',
  edit_instruction TEXT NOT NULL DEFAULT '',
  spec_json TEXT NOT NULL DEFAULT '{}',
  assets_manifest_json TEXT NOT NULL DEFAULT '{}',
  output_file_path TEXT NOT NULL DEFAULT '',
  output_mime TEXT NOT NULL DEFAULT '',
  metadata_json TEXT NOT NULL DEFAULT '{}',
  created_at DOUBLE PRECISION NOT NULL,
  UNIQUE(artifact_id, version_num)
);
CREATE INDEX IF NOT EXISTS artifact_versions_artifact ON public.artifact_versions(artifact_id, version_num);
ALTER TABLE public.artifact_versions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.artifact_versions FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='artifact_versions' AND policyname='knowly_backend_only') THEN
    CREATE POLICY knowly_backend_only ON public.artifact_versions AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
  END IF;
END $$;
