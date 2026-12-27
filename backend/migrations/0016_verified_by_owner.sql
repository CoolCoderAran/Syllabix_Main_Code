-- 0016_verified_by_owner: has the person who can open the account shown that they read mail at its address? (backend/ownership.py)
-- email_verified only says that somebody has opened the link in the mail, which a stranger can do who knows nothing of the account.
-- Additive only.
ALTER TABLE users ADD COLUMN IF NOT EXISTS verified_by_owner BOOLEAN NOT NULL DEFAULT FALSE;

-- Who confirmed an address so far, nobody has written down. Those students show it once: with their password when they first
-- continue with Google, or by a new password. Only accounts that Google has made and that never had a password can't be anybody
-- else's: there is no other way into them.
UPDATE users SET verified_by_owner = TRUE WHERE google_sub IS NOT NULL AND NOT password_set AND email_verified;
