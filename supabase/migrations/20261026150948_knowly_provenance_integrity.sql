-- Additive Stage 1 provenance/policy and immutable blob generations.

CREATE TABLE IF NOT EXISTS artifact_origins(
 user_id TEXT NOT NULL,artifact_kind TEXT NOT NULL,artifact_id TEXT NOT NULL,
 origin_kind TEXT NOT NULL,origin_id TEXT NOT NULL,scope TEXT NOT NULL,
 PRIMARY KEY(user_id,artifact_kind,artifact_id,origin_kind,origin_id,scope)
);
CREATE INDEX IF NOT EXISTS artifact_origin_reverse ON artifact_origins(user_id,origin_kind,origin_id);
CREATE TABLE IF NOT EXISTS origin_authorizations(
 user_id TEXT NOT NULL,origin_kind TEXT NOT NULL,origin_id TEXT NOT NULL,scope TEXT NOT NULL,
 allowed INTEGER NOT NULL CHECK(allowed IN (0,1)),policy_revision INTEGER NOT NULL CHECK(policy_revision>=0),
 PRIMARY KEY(user_id,origin_kind,origin_id,scope)
);
CREATE TABLE IF NOT EXISTS document_originals(
 user_id TEXT NOT NULL,document_id TEXT NOT NULL,generation TEXT NOT NULL,kind TEXT NOT NULL,
 PRIMARY KEY(user_id,document_id)
);
CREATE TABLE IF NOT EXISTS origin_tombstones(
 user_id TEXT NOT NULL,origin_kind TEXT NOT NULL,origin_id TEXT NOT NULL,
 PRIMARY KEY(user_id,origin_kind,origin_id)
);

DO $$ DECLARE target text; BEGIN
FOREACH target IN ARRAY ARRAY['artifact_origins','origin_authorizations','document_originals','origin_tombstones'] LOOP
EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',target);
EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC,anon,authenticated',target);
IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=target AND policyname='knowly_backend_only') THEN
EXECUTE format('CREATE POLICY knowly_backend_only ON public.%I AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false)',target);
END IF; END LOOP; END $$;
