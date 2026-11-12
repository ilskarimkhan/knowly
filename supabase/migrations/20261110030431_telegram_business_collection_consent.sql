-- Experimental per-binding consent. Does not enable message ingestion.
CREATE TABLE IF NOT EXISTS public.telegram_business_collection_consent(
 user_id TEXT NOT NULL,source_id TEXT NOT NULL,binding_version INTEGER NOT NULL,
 consent_version INTEGER NOT NULL,policy_version INTEGER NOT NULL,
 granted_at DOUBLE PRECISION NOT NULL,expires_at DOUBLE PRECISION NOT NULL,
 retention_hours INTEGER NOT NULL,revoked INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(user_id,source_id),
 FOREIGN KEY(user_id,source_id) REFERENCES public.telegram_business_bindings(user_id,source_id) ON DELETE CASCADE,
 CHECK(consent_version>0),CHECK(binding_version>0),CHECK(policy_version>0),
 CHECK(retention_hours BETWEEN 1 AND 168),CHECK(expires_at>granted_at),CHECK(revoked IN (0,1))
);
ALTER TABLE public.telegram_business_collection_consent ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.telegram_business_collection_consent FROM PUBLIC,anon,authenticated;
CREATE POLICY knowly_backend_only ON public.telegram_business_collection_consent
 AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
