-- Cursor contains only queue position, never question or answer text.
CREATE TABLE IF NOT EXISTS public.learning_reminder_scans(
 user_id TEXT PRIMARY KEY,settings_version INTEGER NOT NULL,local_day TEXT NOT NULL,
 scan_until DOUBLE PRECISION NOT NULL,after_due DOUBLE PRECISION NOT NULL,after_id TEXT NOT NULL
);
ALTER TABLE public.learning_reminder_scans ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.learning_reminder_scans FROM PUBLIC,anon,authenticated;
CREATE POLICY knowly_backend_only ON public.learning_reminder_scans
 AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
