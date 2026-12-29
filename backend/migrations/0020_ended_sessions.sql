-- 0020_ended_sessions: the sessions that somebody has logged out of (auth.sign_out). A session is kept in the browser's cookie, so a copy
-- of that would go on working, and so would the cookie that an answer still on its way brings. Only a random number, nothing about whose it was.
CREATE TABLE IF NOT EXISTS ended_sessions (
    id       TEXT PRIMARY KEY,
    ended_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_ended_sessions_time ON ended_sessions (ended_at);
