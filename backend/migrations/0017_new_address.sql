-- 0017_new_address: a new email address waits here until somebody who is logged in to the account has opened the link that went
-- there (settings_store.take_new_address). Until then users.email stays what it was. Additive only.
ALTER TABLE users ADD COLUMN IF NOT EXISTS new_email TEXT;
