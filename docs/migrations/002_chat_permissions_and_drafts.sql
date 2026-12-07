-- Durable backend-only tables for granular per-chat permissions, isolated context, and reply drafts.
CREATE TABLE IF NOT EXISTS public.chat_permissions(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  source_id TEXT NOT NULL DEFAULT '',
  platform TEXT NOT NULL DEFAULT 'telegram',
  chat_id TEXT NOT NULL,
  chat_title TEXT NOT NULL DEFAULT '',
  chat_type TEXT NOT NULL DEFAULT 'group',
  chat_mode TEXT NOT NULL DEFAULT 'off' CHECK(chat_mode IN ('off','read_only','draft_approve','auto_reply')),
  reply_scope TEXT NOT NULL DEFAULT 'schedule_and_tasks',
  max_replies_per_hour INTEGER NOT NULL DEFAULT 3 CHECK(max_replies_per_hour BETWEEN 0 AND 60),
  allow_public_notes INTEGER NOT NULL DEFAULT 0 CHECK(allow_public_notes IN (0,1)),
  owner_chat_id TEXT NOT NULL DEFAULT '',
  last_auto_reply_at DOUBLE PRECISION,
  discovered_notified INTEGER NOT NULL DEFAULT 0 CHECK(discovered_notified IN (0,1)),
  created_at DOUBLE PRECISION NOT NULL,
  updated_at DOUBLE PRECISION NOT NULL,
  UNIQUE(user_id, platform, chat_id)
);
CREATE INDEX IF NOT EXISTS chat_permissions_owner ON public.chat_permissions(user_id, platform, updated_at);
CREATE INDEX IF NOT EXISTS chat_permissions_lookup ON public.chat_permissions(platform, chat_id);
ALTER TABLE public.chat_permissions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.chat_permissions FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='chat_permissions' AND policyname='knowly_backend_only') THEN
    CREATE POLICY knowly_backend_only ON public.chat_permissions AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.chat_context_messages(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  source_id TEXT NOT NULL DEFAULT '',
  platform TEXT NOT NULL DEFAULT 'telegram',
  chat_id TEXT NOT NULL,
  external_message_id TEXT NOT NULL DEFAULT '',
  sender_name TEXT NOT NULL DEFAULT '',
  sender_id TEXT NOT NULL DEFAULT '',
  text TEXT NOT NULL,
  origin_id TEXT NOT NULL DEFAULT '',
  created_at DOUBLE PRECISION NOT NULL,
  UNIQUE(user_id, platform, chat_id, external_message_id)
);
CREATE INDEX IF NOT EXISTS chat_context_messages_chat ON public.chat_context_messages(user_id, platform, chat_id, created_at);
ALTER TABLE public.chat_context_messages ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.chat_context_messages FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='chat_context_messages' AND policyname='knowly_backend_only') THEN
    CREATE POLICY knowly_backend_only ON public.chat_context_messages AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.chat_reply_drafts(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  platform TEXT NOT NULL DEFAULT 'telegram',
  chat_id TEXT NOT NULL,
  chat_title TEXT NOT NULL DEFAULT '',
  trigger_message_id TEXT NOT NULL DEFAULT '',
  trigger_sender TEXT NOT NULL DEFAULT '',
  trigger_text TEXT NOT NULL DEFAULT '',
  draft_text TEXT NOT NULL,
  mode TEXT NOT NULL CHECK(mode IN ('draft_approve','auto_reply')),
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','editing','sent','rejected','blocked')),
  confidence DOUBLE PRECISION NOT NULL DEFAULT 0.0,
  owner_chat_id TEXT NOT NULL DEFAULT '',
  context_origin_ids TEXT NOT NULL DEFAULT '[]',
  created_at DOUBLE PRECISION NOT NULL,
  updated_at DOUBLE PRECISION NOT NULL,
  sent_at DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS chat_reply_drafts_owner ON public.chat_reply_drafts(user_id, status, created_at);
CREATE INDEX IF NOT EXISTS chat_reply_drafts_rate ON public.chat_reply_drafts(user_id, platform, chat_id, status, sent_at);
ALTER TABLE public.chat_reply_drafts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.chat_reply_drafts FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='chat_reply_drafts' AND policyname='knowly_backend_only') THEN
    CREATE POLICY knowly_backend_only ON public.chat_reply_drafts AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
  END IF;
END $$;
