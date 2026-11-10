"""Per-bot voice reply preferences; no audio is stored here."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS telegram_voice_reply_settings(
 user_id TEXT NOT NULL,source_id TEXT NOT NULL,mode TEXT NOT NULL,language TEXT NOT NULL,
 variant TEXT NOT NULL,speed INTEGER NOT NULL,version INTEGER NOT NULL,
 PRIMARY KEY(user_id,source_id),
 FOREIGN KEY(user_id,source_id) REFERENCES sources(user_id,id) ON DELETE CASCADE,
 CHECK(mode IN ('text','voice','always','request')),
 CHECK(language IN ('ru','kk','en')),CHECK(variant IN ('default','f3','m3')),
 CHECK(speed BETWEEN 110 AND 240),CHECK(version>0)
);
"""
