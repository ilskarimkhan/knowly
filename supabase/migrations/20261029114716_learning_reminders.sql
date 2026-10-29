-- Private, explicit review reminder settings.

CREATE TABLE IF NOT EXISTS learning_reminders(
 user_id TEXT PRIMARY KEY,enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
 source_id TEXT NOT NULL,channel_id TEXT NOT NULL,timezone TEXT NOT NULL,
 reminder_time TEXT NOT NULL,quiet_start TEXT,quiet_end TEXT,
 version INTEGER NOT NULL CHECK(version>=1),next_check DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS learning_reminders_due ON learning_reminders(enabled,next_check);
CREATE INDEX IF NOT EXISTS learning_reviews_activity ON learning_reviews(user_id,reviewed_at DESC,id DESC);

ALTER TABLE public.learning_reminders ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.learning_reminders FROM PUBLIC,anon,authenticated;
DO $$ BEGIN
IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename='learning_reminders' AND policyname='knowly_backend_only') THEN
CREATE POLICY knowly_backend_only ON public.learning_reminders AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
END IF;
END $$;
