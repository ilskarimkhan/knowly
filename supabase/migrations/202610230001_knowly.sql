-- Knowly v0.2. Apply with the Supabase SQL editor or python -m app.migrate.
-- Server-only DB connection. The browser uses Supabase Auth and the Knowly API.
CREATE EXTENSION IF NOT EXISTS vector;


CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,platform TEXT NOT NULL,channels TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,source_id TEXT NOT NULL,event_id TEXT NOT NULL,text TEXT NOT NULL,UNIQUE(source_id,event_id));
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,message_id TEXT,title TEXT NOT NULL,minutes INTEGER NOT NULL,deadline TEXT NOT NULL,UNIQUE(user_id,message_id));
CREATE TABLE IF NOT EXISTS schedules(user_id TEXT PRIMARY KEY,timezone TEXT NOT NULL,slots TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS user_state(user_id TEXT PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS task_details(task_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,status TEXT NOT NULL,subject TEXT NOT NULL,exam_weight DOUBLE PRECISION NOT NULL DEFAULT 0,confidence DOUBLE PRECISION NOT NULL DEFAULT 1,not_before TEXT);
CREATE TABLE IF NOT EXISTS schedule_details(user_id TEXT PRIMARY KEY,blocked TEXT NOT NULL,exceptions TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS message_details(message_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,channel_id TEXT NOT NULL,external_id TEXT NOT NULL,occurred_at TEXT NOT NULL,mode TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,kind TEXT NOT NULL,payload TEXT NOT NULL,status TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,available_at DOUBLE PRECISION NOT NULL,lease_until DOUBLE PRECISION,lease_token TEXT,result TEXT,error TEXT,dedupe_key TEXT NOT NULL,UNIQUE(user_id,dedupe_key));
CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,plan_date TEXT NOT NULL,version INTEGER NOT NULL,base_revision INTEGER NOT NULL,content TEXT NOT NULL,UNIQUE(user_id,plan_date));
CREATE TABLE IF NOT EXISTS changes(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,revision INTEGER NOT NULL,kind TEXT NOT NULL,created_at TEXT NOT NULL,entity_id TEXT);
CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,name TEXT NOT NULL,kind TEXT NOT NULL,preview TEXT NOT NULL,text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chunks(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,document_id TEXT NOT NULL,ordinal INTEGER NOT NULL,text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS resources(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,task_id TEXT NOT NULL,content TEXT NOT NULL,UNIQUE(user_id,task_id));
CREATE TABLE IF NOT EXISTS attempts(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,resource_id TEXT NOT NULL,question_id TEXT NOT NULL,request_id TEXT NOT NULL,correct INTEGER NOT NULL,created_at TEXT NOT NULL,UNIQUE(user_id,request_id));
CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,request_id TEXT NOT NULL,response TEXT NOT NULL,UNIQUE(user_id,request_id));
CREATE TABLE IF NOT EXISTS proposals(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,base_revision INTEGER NOT NULL,actions TEXT NOT NULL,status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS source_secrets(source_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,ciphertext TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS source_options(source_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,agent_channels TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS link_codes(code_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL,platform TEXT NOT NULL,expires DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS usage_daily(user_id TEXT NOT NULL,usage_date TEXT NOT NULL,calls INTEGER NOT NULL,PRIMARY KEY(user_id,usage_date));
CREATE TABLE IF NOT EXISTS bot_routes(source_id TEXT NOT NULL,user_id TEXT NOT NULL,channel_id TEXT NOT NULL,service_url TEXT NOT NULL,PRIMARY KEY(source_id,channel_id));
CREATE TABLE IF NOT EXISTS subscriptions(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,source_id TEXT NOT NULL,expires_at DOUBLE PRECISION NOT NULL);
CREATE INDEX IF NOT EXISTS jobs_ready ON jobs(status,available_at);
CREATE INDEX IF NOT EXISTS tasks_owner ON tasks(user_id,deadline);
CREATE INDEX IF NOT EXISTS changes_owner ON changes(user_id,revision);
CREATE INDEX IF NOT EXISTS chunks_owner ON chunks(user_id,document_id);
-- Dimension is configured when selecting an embedding model; no fixed 1536 assumption.
CREATE TABLE IF NOT EXISTS knowledge_vectors(
 id text PRIMARY KEY,
 user_id text NOT NULL,
 chunk_id text NOT NULL,
 model text NOT NULL,
 embedding vector NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS knowledge_vectors_unique ON knowledge_vectors(user_id,chunk_id,model);
CREATE INDEX IF NOT EXISTS knowledge_vectors_owner ON knowledge_vectors(user_id);

-- Composite keys prevent references crossing tenants.
CREATE UNIQUE INDEX IF NOT EXISTS sources_tenant_id ON sources(user_id,id);
CREATE UNIQUE INDEX IF NOT EXISTS messages_tenant_id ON messages(user_id,id);
CREATE UNIQUE INDEX IF NOT EXISTS tasks_tenant_id ON tasks(user_id,id);
CREATE UNIQUE INDEX IF NOT EXISTS documents_tenant_id ON documents(user_id,id);
CREATE UNIQUE INDEX IF NOT EXISTS chunks_tenant_id ON chunks(user_id,id);
CREATE UNIQUE INDEX IF NOT EXISTS resources_tenant_id ON resources(user_id,id);
ALTER TABLE messages ADD CONSTRAINT messages_source_owner FOREIGN KEY(user_id,source_id) REFERENCES sources(user_id,id) ON DELETE CASCADE;
ALTER TABLE tasks ADD CONSTRAINT tasks_message_owner FOREIGN KEY(user_id,message_id) REFERENCES messages(user_id,id) ON DELETE SET NULL (message_id);
ALTER TABLE task_details ADD CONSTRAINT task_details_owner FOREIGN KEY(user_id,task_id) REFERENCES tasks(user_id,id) ON DELETE CASCADE;
ALTER TABLE message_details ADD CONSTRAINT message_details_owner FOREIGN KEY(user_id,message_id) REFERENCES messages(user_id,id) ON DELETE CASCADE;
ALTER TABLE chunks ADD CONSTRAINT chunks_document_owner FOREIGN KEY(user_id,document_id) REFERENCES documents(user_id,id) ON DELETE CASCADE;
ALTER TABLE resources ADD CONSTRAINT resources_task_owner FOREIGN KEY(user_id,task_id) REFERENCES tasks(user_id,id) ON DELETE CASCADE;
ALTER TABLE attempts ADD CONSTRAINT attempts_resource_owner FOREIGN KEY(user_id,resource_id) REFERENCES resources(user_id,id) ON DELETE CASCADE;
ALTER TABLE source_secrets ADD CONSTRAINT source_secrets_owner FOREIGN KEY(user_id,source_id) REFERENCES sources(user_id,id) ON DELETE CASCADE;
ALTER TABLE source_options ADD CONSTRAINT source_options_owner FOREIGN KEY(user_id,source_id) REFERENCES sources(user_id,id) ON DELETE CASCADE;
ALTER TABLE knowledge_vectors ADD CONSTRAINT vectors_chunk FOREIGN KEY(user_id,chunk_id) REFERENCES chunks(user_id,id) ON DELETE CASCADE;
ALTER TABLE tasks ADD CONSTRAINT task_minutes CHECK(minutes BETWEEN 5 AND 480);
ALTER TABLE task_details ADD CONSTRAINT task_status CHECK(status IN ('scheduled','completed','cancelled','needs_review'));

-- Private originals. Never make the bucket public or pass a service key to a frontend.
INSERT INTO storage.buckets(id,name,public,file_size_limit) VALUES('knowly-private','knowly-private',false,10485760)
 ON CONFLICT(id) DO NOTHING;
CREATE POLICY knowly_private_read ON storage.objects FOR SELECT TO authenticated
 USING(bucket_id='knowly-private' AND (storage.foldername(name))[1]=auth.uid()::text);

-- Deny anonymous access and direct writes; mutations run through validated API.
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON users FROM anon, authenticated;
ALTER TABLE sources ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON sources FROM anon, authenticated;
GRANT SELECT ON sources TO authenticated;
CREATE POLICY sources_owner_read ON sources FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE messages ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON messages FROM anon, authenticated;
GRANT SELECT ON messages TO authenticated;
CREATE POLICY messages_owner_read ON messages FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE tasks ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON tasks FROM anon, authenticated;
GRANT SELECT ON tasks TO authenticated;
CREATE POLICY tasks_owner_read ON tasks FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE schedules ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON schedules FROM anon, authenticated;
GRANT SELECT ON schedules TO authenticated;
CREATE POLICY schedules_owner_read ON schedules FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE user_state ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON user_state FROM anon, authenticated;
GRANT SELECT ON user_state TO authenticated;
CREATE POLICY user_state_owner_read ON user_state FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE task_details ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON task_details FROM anon, authenticated;
GRANT SELECT ON task_details TO authenticated;
CREATE POLICY task_details_owner_read ON task_details FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE schedule_details ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON schedule_details FROM anon, authenticated;
GRANT SELECT ON schedule_details TO authenticated;
CREATE POLICY schedule_details_owner_read ON schedule_details FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE message_details ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON message_details FROM anon, authenticated;
GRANT SELECT ON message_details TO authenticated;
CREATE POLICY message_details_owner_read ON message_details FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE jobs ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON jobs FROM anon, authenticated;
ALTER TABLE plans ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON plans FROM anon, authenticated;
GRANT SELECT ON plans TO authenticated;
CREATE POLICY plans_owner_read ON plans FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE changes ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON changes FROM anon, authenticated;
GRANT SELECT ON changes TO authenticated;
CREATE POLICY changes_owner_read ON changes FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON documents FROM anon, authenticated;
GRANT SELECT ON documents TO authenticated;
CREATE POLICY documents_owner_read ON documents FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE chunks ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON chunks FROM anon, authenticated;
GRANT SELECT ON chunks TO authenticated;
CREATE POLICY chunks_owner_read ON chunks FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE resources ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON resources FROM anon, authenticated;
ALTER TABLE attempts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON attempts FROM anon, authenticated;
GRANT SELECT ON attempts TO authenticated;
CREATE POLICY attempts_owner_read ON attempts FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE conversations ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON conversations FROM anon, authenticated;
GRANT SELECT ON conversations TO authenticated;
CREATE POLICY conversations_owner_read ON conversations FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE proposals ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON proposals FROM anon, authenticated;
GRANT SELECT ON proposals TO authenticated;
CREATE POLICY proposals_owner_read ON proposals FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE source_secrets ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON source_secrets FROM anon, authenticated;
ALTER TABLE source_options ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON source_options FROM anon, authenticated;
GRANT SELECT ON source_options TO authenticated;
CREATE POLICY source_options_owner_read ON source_options FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE link_codes ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON link_codes FROM anon, authenticated;
ALTER TABLE usage_daily ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON usage_daily FROM anon, authenticated;
GRANT SELECT ON usage_daily TO authenticated;
CREATE POLICY usage_daily_owner_read ON usage_daily FOR SELECT TO authenticated USING(user_id=auth.uid()::text);
ALTER TABLE knowledge_vectors ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON knowledge_vectors FROM anon, authenticated;
GRANT SELECT ON knowledge_vectors TO authenticated;
CREATE POLICY knowledge_vectors_owner_read ON knowledge_vectors FOR SELECT TO authenticated USING(user_id=auth.uid()::text);

ALTER TABLE bot_routes ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON bot_routes FROM anon,authenticated;
ALTER TABLE subscriptions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON subscriptions FROM anon,authenticated;
