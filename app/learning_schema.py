"""Owner-scoped subjects, topics, manual recall cards and review history."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS learning_subjects(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,name TEXT NOT NULL,name_key TEXT NOT NULL,
 version INTEGER NOT NULL DEFAULT 1,created_at DOUBLE PRECISION NOT NULL,
 UNIQUE(user_id,id),UNIQUE(user_id,name_key)
);
CREATE TABLE IF NOT EXISTS learning_topics(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,subject_id TEXT NOT NULL,name TEXT NOT NULL,name_key TEXT NOT NULL,
 version INTEGER NOT NULL DEFAULT 1,created_at DOUBLE PRECISION NOT NULL,
 UNIQUE(user_id,id),UNIQUE(user_id,subject_id,name_key),
 FOREIGN KEY(user_id,subject_id) REFERENCES learning_subjects(user_id,id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS learning_task_topics(
 user_id TEXT NOT NULL,task_id TEXT NOT NULL,topic_id TEXT NOT NULL,
 PRIMARY KEY(user_id,task_id),
 FOREIGN KEY(user_id,task_id) REFERENCES tasks(user_id,id) ON DELETE CASCADE,
 FOREIGN KEY(user_id,topic_id) REFERENCES learning_topics(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS learning_task_topics_topic ON learning_task_topics(user_id,topic_id);
CREATE TABLE IF NOT EXISTS learning_cards(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,topic_id TEXT NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('mistake','flashcard')),
 prompt TEXT NOT NULL,answer TEXT NOT NULL,note TEXT NOT NULL,created_at DOUBLE PRECISION NOT NULL,
 due_at DOUBLE PRECISION NOT NULL,box INTEGER NOT NULL DEFAULT 0 CHECK(box BETWEEN 0 AND 6),
 version INTEGER NOT NULL DEFAULT 1,archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1)),
 UNIQUE(user_id,id),
 FOREIGN KEY(user_id,topic_id) REFERENCES learning_topics(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS learning_cards_due ON learning_cards(user_id,archived,due_at,id);
CREATE INDEX IF NOT EXISTS learning_cards_topic ON learning_cards(user_id,topic_id);
CREATE TABLE IF NOT EXISTS learning_reviews(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,card_id TEXT NOT NULL,request_id TEXT NOT NULL,
 fingerprint TEXT NOT NULL,rating TEXT NOT NULL,reviewed_at DOUBLE PRECISION NOT NULL,result TEXT NOT NULL,
 UNIQUE(user_id,request_id),
 FOREIGN KEY(user_id,card_id) REFERENCES learning_cards(user_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS learning_reviews_card ON learning_reviews(user_id,card_id,reviewed_at DESC,id);
CREATE TABLE IF NOT EXISTS learning_creation_receipts(
 user_id TEXT NOT NULL,request_id TEXT NOT NULL,fingerprint TEXT NOT NULL,card_id TEXT NOT NULL,
 PRIMARY KEY(user_id,request_id)
);
CREATE TABLE IF NOT EXISTS learning_linked_cards(
 user_id TEXT NOT NULL,card_id TEXT NOT NULL,task_id TEXT NOT NULL,resource_id TEXT NOT NULL,question_hash TEXT NOT NULL,
 PRIMARY KEY(user_id,card_id),UNIQUE(user_id,task_id,resource_id,question_hash),
 FOREIGN KEY(user_id,card_id) REFERENCES learning_cards(user_id,id) ON DELETE CASCADE
);
"""

REMINDER_SCHEMA = """
CREATE TABLE IF NOT EXISTS learning_reminders(
 user_id TEXT PRIMARY KEY,enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
 source_id TEXT NOT NULL,channel_id TEXT NOT NULL,timezone TEXT NOT NULL,
 reminder_time TEXT NOT NULL,quiet_start TEXT,quiet_end TEXT,
 version INTEGER NOT NULL CHECK(version>=1),next_check DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS learning_reminders_due ON learning_reminders(enabled,next_check);
CREATE INDEX IF NOT EXISTS learning_reviews_activity ON learning_reviews(user_id,reviewed_at DESC,id DESC);
CREATE TABLE IF NOT EXISTS learning_reminder_scans(
 user_id TEXT PRIMARY KEY,settings_version INTEGER NOT NULL,local_day TEXT NOT NULL,
 scan_until DOUBLE PRECISION NOT NULL,after_due DOUBLE PRECISION NOT NULL,after_id TEXT NOT NULL
);
"""
