-- 0015_voice_usage: how long a student has spoken to Syllabix AI in a month (voice.py). Only the latest month is kept. Additive only.
CREATE TABLE IF NOT EXISTS voice_usage (
    user_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    month   DATE NOT NULL,                          -- its first day, where the student lives
    seconds INTEGER NOT NULL CHECK (seconds >= 0)
);
