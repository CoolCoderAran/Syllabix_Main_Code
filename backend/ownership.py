"""Does an account belong to whoever reads mail at its address?

Anybody can sign up with any address, or put one on their account. So an address says nothing about an account until the same person
has shown both: that they read mail there, and that they can open the account. Then it is ``users.verified_by_owner``.
(``users.email_verified`` says less: somebody has opened the link in the mail. That may be a stranger who wondered what it is about.)

Until then, somebody may have set the account up with an address that isn't theirs, and wait for its owner to move in. So

* "Continue with Google" doesn't open it just because the address is the same. It takes the password as well, once: what this
  browser has shown is remembered (``remember``) until the password is entered next (``password_was_right``).
* A new password by mail ends every other way into the account (``take_over``).

One way back goes on working, whatever has happened since: the link that an old address gets when a new one has taken its place
(app.restore_address). For somebody whose account was stolen it is the only one, and a thief could end it with a new password by mail.
It can't be kept for an account that somebody else moves in to: a new address waits until whoever is logged in to the account has
opened the link that went there (settings_store.take_new_address), so nobody can put an address there that they don't read.
"""
from __future__ import annotations

import time

from flask import session
from psycopg.errors import UniqueViolation

import calendar_engine

MINUTES = 10            # so long a browser remembers it: enough to look a password up, too short for the next one at a shared computer


def remember(email, google_sub=None) -> None:
    """This browser has shown that it reads mail at the address (in lower case): it came by the link in a mail, or Google says so."""
    session["reads_mail_at"] = {"email": email, "google_sub": google_sub, "ts": int(time.time())}


def _shown():
    shown = session.get("reads_mail_at")
    return shown if shown and time.time() - shown["ts"] < MINUTES * 60 else None


def address_shown() -> str:
    """For the login page, where this usually leads: the address needn't be typed. "" if there is none."""
    shown = _shown()
    return shown["email"] if shown else ""


def password_was_right(conn, user_id) -> None:
    """Somebody has entered the password of this account. If their browser has just shown that it reads mail at its address, the account
    is theirs. The Google account that vouched for the address opens it from now on."""
    shown = _shown()
    if shown is None:
        return
    try:
        conn.execute(
            """UPDATE users SET email_verified = TRUE, verified_by_owner = TRUE, google_sub = COALESCE(%s, google_sub)
                WHERE id = %s AND lower(email) = %s""", (shown["google_sub"], user_id, shown["email"]))
        conn.commit()
    except UniqueViolation:             # by now that Google account opens another one. It is no reason not to log in
        conn.rollback()


def take_over(conn, user_id) -> bool:
    """Somebody has just chosen the password by a link from a mail, so the account is theirs. If nobody knew that before, everything
    else that opens it ends. Returns whether that concerned calendars: the student should hear of it. The caller commits."""
    if conn.execute("SELECT verified_by_owner FROM users WHERE id = %s FOR UPDATE", (user_id,)).fetchone()["verified_by_owner"]:
        return False
    conn.execute("UPDATE users SET verified_by_owner = TRUE WHERE id = %s", (user_id,))
    return shut_out(conn, user_id)


def shut_out(conn, user_id) -> bool:
    """End what opens the account or reads along besides the password and the browsers that are logged in, which the caller sees to:
    the login with Google, the keys of connected calendars and the private calendar link. Returns whether calendars were among it."""
    conn.execute("UPDATE users SET google_sub = NULL WHERE id = %s", (user_id,))
    return calendar_engine.log_out(conn, user_id)
