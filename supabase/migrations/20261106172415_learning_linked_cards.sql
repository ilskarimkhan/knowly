-- Source-backed cards hold only identifiers; question and answer stay in the pack.
CREATE TABLE IF NOT EXISTS public.learning_linked_cards(
 user_id TEXT NOT NULL,card_id TEXT NOT NULL,task_id TEXT NOT NULL,resource_id TEXT NOT NULL,question_hash TEXT NOT NULL,
 PRIMARY KEY(user_id,card_id),UNIQUE(user_id,task_id,resource_id,question_hash),
 FOREIGN KEY(user_id,card_id) REFERENCES public.learning_cards(user_id,id) ON DELETE CASCADE
);
ALTER TABLE public.learning_linked_cards ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.learning_linked_cards FROM PUBLIC,anon,authenticated;
CREATE POLICY knowly_backend_only ON public.learning_linked_cards
 AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
