-- Durable backend-only tables for Tiered Brain, Session Context, MCDA Matrices, Auth Hub, and Web Watcher.
CREATE TABLE IF NOT EXISTS public.auth_hub_accounts(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  account_label TEXT,
  ciphertext TEXT NOT NULL,
  scopes TEXT NOT NULL,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(user_id, provider)
);
CREATE INDEX IF NOT EXISTS auth_hub_accounts_owner ON public.auth_hub_accounts(user_id, provider);
ALTER TABLE public.auth_hub_accounts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.auth_hub_accounts FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='auth_hub_accounts' AND policyname='knowly_backend_only') THEN
    CREATE POLICY knowly_backend_only ON public.auth_hub_accounts AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.auth_hub_sessions(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  state_hash TEXT NOT NULL UNIQUE,
  verifier_ciphertext TEXT NOT NULL,
  redirect_uri TEXT NOT NULL,
  scopes TEXT NOT NULL,
  created_at DOUBLE PRECISION NOT NULL,
  expires_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS auth_hub_sessions_expiry ON public.auth_hub_sessions(expires_at);
CREATE INDEX IF NOT EXISTS auth_hub_sessions_owner ON public.auth_hub_sessions(user_id, provider);
ALTER TABLE public.auth_hub_sessions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.auth_hub_sessions FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='auth_hub_sessions' AND policyname='knowly_backend_only') THEN
    CREATE POLICY knowly_backend_only ON public.auth_hub_sessions AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.web_watcher_targets(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  url TEXT NOT NULL,
  title TEXT NOT NULL,
  selector TEXT NOT NULL DEFAULT '',
  interval_hours INTEGER NOT NULL DEFAULT 24,
  last_checked_at TEXT,
  last_hash TEXT,
  last_snapshot_text TEXT,
  last_snapshot_html TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  last_change_detected_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS web_watcher_targets_owner ON public.web_watcher_targets(user_id, status);
CREATE INDEX IF NOT EXISTS web_watcher_targets_active ON public.web_watcher_targets(status, interval_hours);
ALTER TABLE public.web_watcher_targets ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.web_watcher_targets FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='web_watcher_targets' AND policyname='knowly_backend_only') THEN
    CREATE POLICY knowly_backend_only ON public.web_watcher_targets AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.web_watcher_changes(
  id TEXT PRIMARY KEY,
  target_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  detected_at TEXT NOT NULL,
  previous_hash TEXT NOT NULL,
  new_hash TEXT NOT NULL,
  diff_summary TEXT NOT NULL,
  diff_additions TEXT NOT NULL,
  diff_deletions TEXT NOT NULL,
  screenshot_path TEXT,
  notified_in_telegram INTEGER NOT NULL DEFAULT 0,
  FOREIGN KEY(target_id) REFERENCES public.web_watcher_targets(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS web_watcher_changes_target ON public.web_watcher_changes(target_id, detected_at);
CREATE INDEX IF NOT EXISTS web_watcher_changes_user ON public.web_watcher_changes(user_id, detected_at);
ALTER TABLE public.web_watcher_changes ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.web_watcher_changes FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='web_watcher_changes' AND policyname='knowly_backend_only') THEN
    CREATE POLICY knowly_backend_only ON public.web_watcher_changes AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.brain_proposals(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  created_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS brain_proposals_owner ON public.brain_proposals(user_id, status);
ALTER TABLE public.brain_proposals ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.brain_proposals FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='brain_proposals' AND policyname='knowly_backend_only') THEN
    CREATE POLICY knowly_backend_only ON public.brain_proposals AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.user_session_contexts(
  user_id TEXT PRIMARY KEY,
  payload_json TEXT NOT NULL,
  updated_at DOUBLE PRECISION NOT NULL
);
ALTER TABLE public.user_session_contexts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.user_session_contexts FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='user_session_contexts' AND policyname='knowly_backend_only') THEN
    CREATE POLICY knowly_backend_only ON public.user_session_contexts AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.smart_choice_matrices(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS smart_choice_matrices_owner ON public.smart_choice_matrices(user_id, created_at);
ALTER TABLE public.smart_choice_matrices ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.smart_choice_matrices FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='smart_choice_matrices' AND policyname='knowly_backend_only') THEN
    CREATE POLICY knowly_backend_only ON public.smart_choice_matrices AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
  END IF;
END $$;
