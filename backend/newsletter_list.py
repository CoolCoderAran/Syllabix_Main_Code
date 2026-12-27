"""Who gets the newsletter: our own list, and the contacts at Resend that follow it. An address gets onto it with the sign-up, the form
on the landing page or the switch in the settings, and off it with the switch or the link in every newsletter."""
import logging

import db
import email_service

logger = logging.getLogger("syllabix.newsletter")


def subscribe(email, *, welcome=True):
    """Record a newsletter opt-in, sync it to Resend, and (for a new opt-in)
    queue the confirmation email. Never raises; all email work is backgrounded."""
    conn = None
    try:
        conn = db.get_db()
        inserted = conn.execute(
            """INSERT INTO newsletter_subscribers (email)
               VALUES (%s) ON CONFLICT (email) DO NOTHING RETURNING email""",
            (email,),
        ).fetchone()
        conn.execute(
            "UPDATE users SET newsletter_subscribed = TRUE WHERE lower(email) = %s",
            (email,),
        )
        conn.commit()
    except Exception:
        if conn is not None:
            conn.rollback()
        logger.warning("Could not store newsletter subscription.", exc_info=True)
        return False
    email_service.sync_newsletter_contact(email, subscribed=True)
    if welcome and inserted is not None:
        email_service.send_newsletter_welcome_email(email)
    return True


def unsubscribe(email):
    """Opt an address out everywhere we keep it. Never raises."""
    conn = None
    try:
        conn = db.get_db()
        conn.execute(
            "UPDATE users SET newsletter_subscribed = FALSE WHERE lower(email) = %s",
            (email,),
        )
        conn.execute("DELETE FROM newsletter_subscribers WHERE lower(email) = %s", (email,))
        conn.commit()
    except Exception:
        if conn is not None:
            conn.rollback()
        logger.warning("Could not process unsubscribe.", exc_info=True)
        return False
    email_service.sync_newsletter_contact(email, subscribed=False)
    return True
