
CREATE TABLE IF NOT EXISTS queue_turns(
 user_id TEXT NOT NULL,lane TEXT NOT NULL,last_served DOUBLE PRECISION NOT NULL,
 PRIMARY KEY(user_id,lane)
);
CREATE INDEX IF NOT EXISTS queue_turns_lane ON queue_turns(lane,last_served);
CREATE TABLE IF NOT EXISTS outbound_limits(
 scope TEXT PRIMARY KEY,user_id TEXT NOT NULL,tokens DOUBLE PRECISION NOT NULL,
 updated_at DOUBLE PRECISION NOT NULL,blocked_until DOUBLE PRECISION NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS outbound_limits_owner ON outbound_limits(user_id);
CREATE INDEX IF NOT EXISTS outbound_limits_expiry ON outbound_limits(updated_at);

DO $$ DECLARE target text; BEGIN
FOREACH target IN ARRAY ARRAY['queue_turns','outbound_limits'] LOOP
EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',target);
EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC,anon,authenticated',target);
IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=target AND policyname='knowly_backend_only') THEN
EXECUTE format('CREATE POLICY knowly_backend_only ON public.%I AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false)',target);
END IF;
END LOOP; END $$;
