-- 0018_former_passwords: what the password of an account was before it or the address changed, for a week and only as its hash.
-- Whoever wants to undo a new address has to know it, unless it is certain that the old one was theirs (ownership.knew_password).
CREATE TABLE IF NOT EXISTS former_passwords (
    user_id       BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    password_hash TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()         -- when it or the address changed last
);
