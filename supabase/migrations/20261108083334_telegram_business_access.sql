-- Private configuration only; business message ingestion remains disabled.
CREATE TABLE IF NOT EXISTS public.telegram_business_bindings(
 user_id TEXT NOT NULL,source_id TEXT NOT NULL,connection_hash TEXT NOT NULL,
 connection_cipher TEXT NOT NULL,rules_cipher TEXT NOT NULL,owner_chat_id TEXT NOT NULL,
 source_secret_hash TEXT NOT NULL,version INTEGER NOT NULL,revoked INTEGER NOT NULL DEFAULT 0,
 updated_at DOUBLE PRECISION NOT NULL,
 PRIMARY KEY(user_id,source_id),UNIQUE(source_id),
 FOREIGN KEY(user_id,source_id) REFERENCES public.sources(user_id,id) ON DELETE CASCADE
);
ALTER TABLE public.telegram_business_bindings ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.telegram_business_bindings FROM PUBLIC,anon,authenticated;
CREATE POLICY knowly_backend_only ON public.telegram_business_bindings
 AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
