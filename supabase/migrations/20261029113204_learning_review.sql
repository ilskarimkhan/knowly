-- Private learning data; backend is the sole Data API client.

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

DO $$ DECLARE target text; BEGIN
FOREACH target IN ARRAY ARRAY['learning_subjects','learning_topics','learning_task_topics','learning_cards','learning_reviews','learning_creation_receipts'] LOOP
EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',target);
EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC,anon,authenticated',target);
IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=target AND policyname='knowly_backend_only') THEN
EXECUTE format('CREATE POLICY knowly_backend_only ON public.%I AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false)',target);
END IF;
END LOOP; END $$;
