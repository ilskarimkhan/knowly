-- Backend-only settings for optional Telegram voice replies.
CREATE TABLE IF NOT EXISTS public.telegram_voice_reply_settings(
 user_id TEXT NOT NULL,source_id TEXT NOT NULL,mode TEXT NOT NULL,language TEXT NOT NULL,
 variant TEXT NOT NULL,speed INTEGER NOT NULL,version INTEGER NOT NULL,
 PRIMARY KEY(user_id,source_id),
 FOREIGN KEY(user_id,source_id) REFERENCES public.sources(user_id,id) ON DELETE CASCADE,
 CHECK(mode IN ('text','voice','always','request')),
 CHECK(language IN ('ru','kk','en')),CHECK(variant IN ('default','f3','m3')),
 CHECK(speed BETWEEN 110 AND 240),CHECK(version>0)
);
ALTER TABLE public.telegram_voice_reply_settings ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.telegram_voice_reply_settings FROM PUBLIC,anon,authenticated;
CREATE POLICY knowly_backend_only ON public.telegram_voice_reply_settings
 AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
