-- 007_chat.sql
-- Chat threads. The conversation state itself lives in LangGraph's checkpoint tables
-- (created by PostgresSaver.setup()); this table records who owns each thread, so a
-- user can only ever read or resume their own conversations.
CREATE TABLE app.chat_thread (
    thread_id       TEXT PRIMARY KEY,
    user_id         UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
    title           TEXT,
    status          TEXT,
    dataset         TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_chat_thread_user ON app.chat_thread (user_id, updated_at DESC);
